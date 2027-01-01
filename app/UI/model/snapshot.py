"""Versioned snapshots of solid geometry and session undo/redo history."""
import io
from contextlib import contextmanager
import json
import math
import os
import tempfile
import zipfile
from pathlib import Path

import build123d as cad
from OCP.BRep import BRep_Builder
from OCP.BRepTools import BRepTools
from OCP.TopAbs import TopAbs_COMPOUND, TopAbs_COMPSOLID, TopAbs_SOLID
from OCP.TopoDS import TopoDS, TopoDS_Shape
from UI.model.derive_solid import DERIVED_KINDS
from UI.model.sheet_edge_flange import TEARDROP_HEM_ARCHIVE,CLOSED_HEM_ARCHIVE
from UI.model.polygon_point_loft import POLYGON_POINT_ARCHIVE, POLYGON_POINT_TIPS
from UI.model.elliptical_direction_loft import ELLIPTICAL_DIRECTION_ARCHIVE, ELLIPTICAL_DIRECTION
from UI.model.polygon_direction_loft import POLYGON_DIRECTION_ARCHIVE, validate_polygon_direction
from UI.model.polygon_loft_wall_support import POLYGON_WALL_ARCHIVE, polygon_wall_records
from UI.model.elliptical_direction_bore import ELLIPTICAL_BORE_ARCHIVE, ELLIPTICAL_DIRECTION_BORE
from UI.model.profile_identity import ELLIPSE_PROFILE_ARCHIVE
from UI.model.parallel_polygon_taper import POLYGON_PARALLEL_TAPER_ARCHIVE, POLYGON_PARALLEL_TAPER
from UI.model.closed_elliptical_polygon_loft import (
    ELLIPTICAL_POLYGON_BORE_ARCHIVE, ELLIPTICAL_POLYGON_COMBINED_ARCHIVE, ELLIPTICAL_POLYGON_CORRESPONDENCE_ARCHIVE,
    ELLIPTICAL_POLYGON_RING_ARCHIVE, elliptical_polygon_options,
)
from UI.model.loft_section_sources import (
    NATIVE_LOFT_BORE_ARCHIVE, NATIVE_OPEN_LOFT_BORE_ARCHIVE, native_loft_bores_used,
)
from UI.model.closed_polygon_ring import (
    CLOSED_POLYGON_RING_ARCHIVE, CLOSED_POLYGON_BORE_ARCHIVE, CLOSED_POLYGON_CORNERS_ARCHIVE,
    CLOSED_POLYGON_RESAMPLE_ARCHIVE, closed_polygon_ring_used, closed_polygon_bore_used,
    closed_polygon_corners_used, closed_polygon_resample_used,
    CLOSED_POLYGON_MULTI_BORE_ARCHIVE, closed_polygon_multi_bore_used,
)
from UI.model.sweep_exact_parallel_twist import EXACT_PARALLEL_TWIST_ARCHIVE, exact_parallel_twist_used
from UI.model.parallel_sweep_native import (EXACT_PARALLEL_ARCHIVE, EXACT_PARALLEL_SWEEP,
                                           EXACT_PARALLEL_TAPER_ARCHIVE, EXACT_PARALLEL_TAPER)
from UI.model.variable_axial_point_loft import (VARIABLE_AXIAL_ARCHIVE, VARIABLE_AXIAL_TIPS,
                                               OFFSET_AXIAL_ARCHIVE, OFFSET_AXIAL_CENTERS,
                                               ROTATED_AXIAL_ARCHIVE, ROTATED_AXIAL_SECTIONS)
from UI.model.derive_parameters import DERIVE_PARAMETER_ARCHIVE, DERIVE_LINK_KINDS, PARAMETER_LINKS
from UI.model.derive_sketch import DERIVE_SKETCH_KIND
from UI.model.timeline import validate_timeline
from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_blend import has_sketch_line_blend_manifest
from UI.model.sketch_curve_blend import has_sketch_curve_blend_manifest
from UI.model.sketch_point_curve import has_v39_sketch_constraint
from UI.model.sketch_offset_ellipse import has_v40_sketch_offset_manifest
from UI.model.sketch_corners import has_v40_sketch_corner_manifest
from UI.model.document_units import validate_units
from UI.model.surface_body import (CYLINDER_EXTEND_KIND, CYLINDER_OFFSET_KIND, POINT_PATCH_KIND, SWEEP_ARC_SURFACE_KIND, SPLIT_TRIM_SURFACE_KIND, TOLERANT_OPEN_SHELL_KIND, RESTORE_OUTER_TRIM_KIND, EXTEND_OPPOSITE_SURFACE_KIND, TWO_POINT_PATCH_KIND,
                                   has_surface_manifest)
from UI.model.placed_primitive import PLACED_PRIMITIVE_ARCHIVE, PLACED_PRIMITIVE_KIND, validate_primitive_options
from UI.model.project_to_surface import ADVANCED_SURFACE_SKETCH_MODES, PARALLEL_CURVE_MODES,GENERATED_AXIAL_SKETCH_ARCHIVE,GENERATED_AXIAL_SKETCH_MODES,SPLINE_ISO_VECTOR_MODE,SPLINE_ISO_VECTOR_ARCHIVE,RATIONAL_SPLINE_VECTOR_MODE,RATIONAL_SPLINE_VECTOR_ARCHIVE,WEIGHTED_CHART_VECTOR_MODE,WEIGHTED_CHART_VECTOR_ARCHIVE
from UI.model.spline_iso_vector import (
    CONIC_SPLINE_VECTOR_ARCHIVE, CONIC_SPLINE_VECTOR_MODES, HOLED_SPLINE_VECTOR_ARCHIVE, HOLED_SPLINE_VECTOR_MODES,
)
from UI.model.project_to_surface import SECTION_GROUP_MODES, has_sketch_surface_projection_manifest
from UI.model.sketch_intersection_groups import (
    NESTED_CONIC_SECTION_ARCHIVE, NESTED_NATIVE_SECTION_ARCHIVE,
    has_native_planar_topology, has_nested_section_topology,
)
from UI.model.sketch_planar_vertex_projection import PLANAR_VERTEX_CLOSEST, PLANAR_VERTEX_CLOSEST_ARCHIVE
from UI.model.sketch_round_vertex_projection import (
    BEZIER_VERTEX_CLOSEST, BEZIER_VERTEX_CLOSEST_ARCHIVE, ROUND_VERTEX_CLOSEST, ROUND_VERTEX_CLOSEST_ARCHIVE,
    RATIONAL_BEZIER_VERTEX_CLOSEST, RATIONAL_BEZIER_VERTEX_CLOSEST_ARCHIVE,
    RATIONAL_BSPLINE_VERTEX_CLOSEST, RATIONAL_BSPLINE_VERTEX_CLOSEST_ARCHIVE,
    OPENED_RATIONAL_BSPLINE_VERTEX_CLOSEST, OPENED_RATIONAL_BSPLINE_VERTEX_CLOSEST_ARCHIVE,
    OPENED_RECTANGULAR_RATIONAL_BSPLINE_VERTEX_CLOSEST, OPENED_RECTANGULAR_RATIONAL_BSPLINE_VERTEX_CLOSEST_ARCHIVE,
    MULTI_OPENED_RECTANGULAR_BSPLINE_VERTEX_CLOSEST,MULTI_OPENED_RECTANGULAR_BSPLINE_VERTEX_CLOSEST_ARCHIVE,
    CHAMFERED_RATIONAL_BSPLINE_VERTEX_CLOSEST, CHAMFERED_RATIONAL_BSPLINE_VERTEX_ARCHIVE,
    OPENED_CHAMFERED_BSPLINE_VERTEX_CLOSEST,
)
from UI.model.tracked_generic_trim_sections import (
    GENERIC_TRIM_ENDPOINTS, GENERIC_TRIM_SECTION_ARCHIVE, MULTI_OPENING_TRIM_SECTION_ARCHIVE, DENSE_OPENING_TRIM_SECTION_ARCHIVE, GENERIC_ROUND_OPENING_WITNESSES, ROUND_OPENING_TRIM_SECTION_ARCHIVE, GENERIC_TRIM_PLATE_ELLIPSE, PLATE_ELLIPSE_TRIM_ARCHIVE, PLATE_ELLIPSE_ROUND_TRIM_ARCHIVE, TRACKED_GENERIC_TRIM,
)
from UI.model.tracked_generic_cylinder_rails import TRACKED_GENERIC_CYLINDER_RAILS, TRACKED_GENERIC_CYLINDER_RAILS_ARCHIVE
from UI.model.tracked_generic_spherical_arcs import TRACKED_GENERIC_SPHERICAL_ARCS, TRACKED_GENERIC_SPHERICAL_ARCS_ARCHIVE
from UI.model.spherical_seam_normalization import SPHERICAL_SEAM_NORMALIZED_ARCS, SPHERICAL_SEAM_NORMALIZED_ARCHIVE
from UI.model.sketch_bezier_point_projection import (
    BEZIER_POINT_ARCHIVE, BEZIER_POINT_MODES, RECTANGULAR_BEZIER_POINT_ARCHIVE, RECTANGULAR_BEZIER_POINT_MODES,
)
from UI.model.sketch_conical_opening_point import (
    CONICAL_OPENING_CLOSEST_ARCHIVE, CONICAL_OPENING_CLOSEST_MODES, CONICAL_TWO_OPENING_ARCHIVE,
    CONICAL_TWO_OPENING_CLOSEST_MODES,
)
from UI.model.sketch_conical_point_projection import CONICAL_POINT_ARCHIVE, CONICAL_POINT_MODES
from UI.model.sketch_cylindrical_opening_point import (
    CYLINDRICAL_OPENING_CLOSEST_ARCHIVE, CYLINDRICAL_OPENING_CLOSEST_MODES,
)
from UI.model.sketch_cylindrical_point_projection import CYLINDRICAL_POINT_ARCHIVE, CYLINDRICAL_POINT_MODES
from UI.model.sketch_spherical_point_projection import SPHERICAL_POINT_ARCHIVE, SPHERICAL_POINT_MODES
from UI.model.sketch_spherical_patch_point import SPHERICAL_PATCH_POINT_ARCHIVE, SPHERICAL_PATCH_POINT_MODES
from UI.model.sketch_spherical_polar_patch_point import SPHERICAL_POLAR_PATCH_POINT_ARCHIVE, SPHERICAL_POLAR_PATCH_POINT_MODES
from UI.model.sketch_spherical_sector_point import SPHERICAL_SECTOR_POINT_ARCHIVE, SPHERICAL_SECTOR_POINT_MODES
from UI.model.sketch_toroidal_point_projection import TOROIDAL_POINT_ARCHIVE, TOROIDAL_POINT_MODES
from UI.model.sketch_planar_elliptic_point import PLANAR_ELLIPTIC_POINT_ARCHIVE, PLANAR_ELLIPTIC_POINT_REGION
from UI.model.sketch_planar_native_ray import PLANAR_NATIVE_RAY_ARCHIVE, PLANAR_NATIVE_RAY_REGION
from UI.model.sketch_planar_spline_boundary_path import (
    PLANAR_SPLINE_BOUNDARY_ARCHIVE, PLANAR_SPLINE_BOUNDARY_WITNESS, PLANAR_SPLINE_BOUNDARY_PIPE_ARCHIVE,
)
from UI.model.sketch_planar_native_closest import (
    PLANAR_NATIVE_CLOSEST_ARCHIVE, PLANAR_NATIVE_CLOSEST_REGION, PLANAR_SPLINE_CLOSEST_ARCHIVE,
    native_planar_closest_uses_splines,
)
from UI.model.sketch_planar_round_point import PLANAR_ROUND_POINT_ARCHIVE, PLANAR_ROUND_POINT_REGION
from UI.model.sketch_planar_point_projection import (
    PLANAR_DATUM_POINT_CLOSEST, PLANAR_DATUM_POINT_CLOSEST_ARCHIVE, PLANAR_POINT_CLOSEST, PLANAR_POINT_CLOSEST_ARCHIVE,
    PLANAR_POINT_AXIS_VECTOR, PLANAR_POINT_AXIS_VECTOR_ARCHIVE, PLANAR_POINT_VECTOR, PLANAR_POINT_VECTOR_ARCHIVE,
    PLANAR_POINT_GEOMETRY_VECTOR, PLANAR_POINT_GEOMETRY_VECTOR_ARCHIVE,
    PLANAR_VERTEX_GEOMETRY_VECTOR, PLANAR_VERTEX_GEOMETRY_VECTOR_ARCHIVE,
)
from UI.model.sketch_spline_meridian_closest import (
    EQUATORIAL_SECTOR_ARCHIVE, EQUATORIAL_SECTOR_MODES,
    MERIDIAN_SPLINE_ARCHIVE, MERIDIAN_SPLINE_MODES, PARALLEL_SPLINE_ARCHIVE, PARALLEL_SPLINE_MODES,
    SECTOR_SPLINE_ARCHIVE, SECTOR_SPLINE_MODES, TORUS_MERIDIAN_CLAMP, TORUS_MERIDIAN_CLAMP_ARCHIVE,
    SPHERE_MERIDIAN_CLAMP, SPHERE_MERIDIAN_CLAMP_ARCHIVE,
)
from UI.model.sketch_trimmed_round_closest import NEW_ROUND_PATCH_ARCHIVE_MODES, ROUND_PATCH_PROJECTION_VERSION
from UI.model.cylinder_arc_clamp_link import CYLINDER_ARC_CLAMP_ARCHIVE, CYLINDER_ARC_CLAMP_MODE
from UI.model.cylinder_axial_projection_link import CYLINDER_AXIAL_RIM_ARCHIVE, CYLINDER_AXIAL_RIM_WITNESS
from UI.model.sketch_links import has_sketch_vertex_projection_manifest
from UI.model.sketch_text_layout import has_advanced_sketch_text_manifest
from UI.model.sketch_pattern import (has_v41_sketch_pattern_manifest,
                                     has_rectangular_pattern_distribution_manifest,
                                     has_sketch_pattern_suppression_manifest)
from UI.model.drawing_detail_view import MANUAL_DETAIL_ARCHIVE, MANUAL_DETAIL_DESTINATION
from UI.model.drawing_section_view import MANUAL_SECTION_ARCHIVE, MANUAL_SECTION_DESTINATION
from UI.model.sheet_base_flange import RULE_BEND_RELIEF,RULE_BEND_RELIEF_ARCHIVE
from UI.model.document_mesh_faceted_surface import FACETED_SURFACE_ARCHIVE,FACETED_SURFACE_KIND
from UI.model.closed_surface_stitch import CLOSED_STITCH_KIND
from UI.model.manifold_surface_stitch import MANIFOLD_STITCH_ARCHIVE_VERSION, MANIFOLD_STITCH_MODE
from UI.model.cavity_surface_stitch import CAVITY_STITCH_ARCHIVE,CAVITY_STITCH_MODE
from UI.model.independent_surface_stitch import INDEPENDENT_STITCH_ARCHIVE,INDEPENDENT_STITCH_MODE
from UI.model.trim_extrusion_round_slot import TRIM_EXTRUSION_ROUND_SLOT_ARCHIVE, TRIM_EXTRUSION_ROUND_SLOT_KIND
from UI.model.parametric_surface_extension import (
    EXTEND_PARAMETRIC_SURFACE_KIND, PARAMETRIC_SURFACE_EXTEND_VERSION, TRIM_PARAMETRIC_SURFACE_KIND,
    GENERATED_SURFACE_RANGE_ARCHIVE,generated_range_used,
)
from UI.model.cylindrical_surface_thicken import (
    CYLINDRICAL_THICKEN_CUT_KIND, CYLINDRICAL_THICKEN_KIND, SYMMETRIC_CYLINDRICAL_THICKEN_KIND,
)
from UI.model.sketch_text_frame import (
    has_sketch_text_frame_alignment_manifest, has_sketch_text_frame_manifest,
)
from UI.model.appearance_palette import has_appearance_asset_manifest, has_appearance_finish_manifest
from UI.model.document_view import validate_document_view
from UI.model.shell_region_bookmark import (
    EXTRUSION_SHELL_REGION_ARCHIVE, LOFT_SHELL_REGION_ARCHIVE, SHELL_REGION_SET_ARCHIVE_VERSION,
    has_extrusion_shell_region_bookmarks, has_loft_shell_region_bookmarks, has_shell_region_bookmarks,
)
from UI.model.component_opacity import COMPONENT_OPACITY_ARCHIVE_VERSION, validate_component_opacities
from UI.model.component_origin_frame import COMPONENT_ORIGIN_ARCHIVE_VERSION, validate_component_origins
from UI.model.sketch_component_origin import (
    LINKED_ORIGIN_ARCHIVE, LINKED_ORIGIN_WITNESS, NESTED_ORIGIN_ARCHIVE, NESTED_ORIGIN_WITNESS,
    ORIGIN_PLACEMENT_REVIEW, ORIGIN_PLACEMENT_REVIEW_ARCHIVE, ORIGIN_WITNESS, ORIGIN_WITNESS_ARCHIVE,
    SHARED_ROOT_ORIGIN_ARCHIVE, SHARED_ROOT_ORIGIN_WITNESS,
)
from UI.model.sketch_projection_support import SURFACE_SUPPORT_PROJECTION_ARCHIVE, SURFACE_SUPPORT_REFERENCE
from UI.model.sketch_rectangle_closest import PLANAR_RECTANGLE_CLOSEST, PLANAR_RECTANGLE_CLOSEST_ARCHIVE
from UI.model.sketch_disk_closest import PLANAR_DISK_CLOSEST, PLANAR_DISK_CLOSEST_ARCHIVE
from UI.model.sketch_elliptic_disk_closest import (
    PLANAR_ELLIPTIC_DISK_CLOSEST,PLANAR_ELLIPTIC_DISK_ARCHIVE,
    PLANAR_ELLIPTIC_OPENINGS_CLOSEST,PLANAR_ELLIPTIC_OPENINGS_ARCHIVE,
    PLANAR_ELLIPTIC_CONIC_OPENINGS_CLOSEST,PLANAR_ELLIPTIC_CONIC_OPENINGS_ARCHIVE,
)
from UI.model.sketch_convex_closest import PLANAR_CONVEX_CLOSEST, PLANAR_CONVEX_CLOSEST_ARCHIVE
from UI.model.sketch_conic_polygon_closest import PLANAR_CONIC_CONVEX_CLOSEST,PLANAR_CONIC_CONVEX_ARCHIVE
from UI.model.sketch_conic_pierced_region import PLANAR_CONIC_PIERCED_CLOSEST, PLANAR_CONIC_PIERCED_ARCHIVE
from UI.model.sketch_conic_region_closest import PLANAR_CONIC_REGION_CLOSEST, PLANAR_CONIC_REGION_ARCHIVE
from UI.model.sketch_conic_round_closest import PLANAR_CONIC_ROUND_MODES,PLANAR_CONIC_ROUND_ARCHIVE
from UI.model.sketch_spline_elliptic_circular_rim import PLANAR_SPLINE_ELLIPTIC_RIM_ARCHIVE, PLANAR_SPLINE_ELLIPTIC_RIM_CLOSEST
from UI.model.sketch_spline_elliptic_knot_rim import PLANAR_SPLINE_ELLIPTIC_KNOT_RIM_ARCHIVE, PLANAR_SPLINE_ELLIPTIC_KNOT_RIM_CLOSEST
from UI.model.sketch_spline_elliptic_two_endpoint_rims import (
    PLANAR_SPLINE_ELLIPTIC_TWO_ENDPOINT_RIMS_ARCHIVE, PLANAR_SPLINE_ELLIPTIC_TWO_ENDPOINT_RIMS_CLOSEST,
    PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_ARCHIVE, PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_CLOSEST,
)
from UI.model.sketch_spline_elliptic_endpoint_rim import (
    PLANAR_SPLINE_ELLIPTIC_ENDPOINT_RIM_ARCHIVE, PLANAR_SPLINE_ELLIPTIC_ENDPOINT_RIM_CLOSEST,
)
from UI.model.sketch_spline_elliptic_inside_rim import (
    PLANAR_SPLINE_ELLIPTIC_INSIDE_RIM_ARCHIVE, PLANAR_SPLINE_ELLIPTIC_INSIDE_RIM_CLOSEST,
)
from UI.model.sketch_spline_elliptic_multi_rim import PLANAR_SPLINE_ELLIPTIC_MULTI_RIM_ARCHIVE, PLANAR_SPLINE_ELLIPTIC_MULTI_RIM_CLOSEST
from UI.model.sketch_spline_elliptic_closest import PLANAR_SPLINE_ELLIPTIC_ARCHIVE, PLANAR_SPLINE_ELLIPTIC_CLOSEST
from UI.model.sketch_spline_polygon_closest import PLANAR_SPLINE_CONVEX_CLOSEST,PLANAR_SPLINE_CONVEX_ARCHIVE
from UI.model.sketch_eccentric_planar_region import ECCENTRIC_PLANAR_ARCHIVE, ECCENTRIC_PLANAR_MODES
from UI.model.sketch_segment_pierced_region import PLANAR_SEGMENT_PIERCED_CLOSEST, PLANAR_SEGMENT_PIERCED_ARCHIVE
from UI.model.sketch_spline_pierced_region import PLANAR_SPLINE_PIERCED_CLOSEST, PLANAR_SPLINE_PIERCED_ARCHIVE
from UI.model.sketch_spline_region_closest import PLANAR_SPLINE_REGION_CLOSEST, PLANAR_SPLINE_REGION_ARCHIVE
from UI.model.sketch_spline_cylinder_closest import (
    SPLINE_CYLINDER_CLOSEST, SPLINE_CYLINDER_ARCHIVE, SPLINE_CYLINDER_COVERAGE, SPLINE_CYLINDER_COVERAGE_ARCHIVE,
    SPLINE_SECTOR_COVERAGE, SPLINE_SECTOR_COVERAGE_ARCHIVE,
)
from UI.model.sketch_cylinder_spatial_spline import (
    CYLINDER_SPATIAL_SPLINE_ARCHIVE, CYLINDER_SPATIAL_SPLINE_CLOSEST,
    CYLINDER_WEIGHTED_SPATIAL_SPLINE_ARCHIVE, CYLINDER_WEIGHTED_SPATIAL_SPLINE,
    CYLINDER_WEIGHTED_SPATIAL_CLAMP_ARCHIVE, CYLINDER_WEIGHTED_SPATIAL_CLAMP,
    CYLINDER_WEIGHTED_SPATIAL_SIDE_ARCHIVE, CYLINDER_WEIGHTED_SPATIAL_SIDE,
    CYLINDER_WEIGHTED_SPATIAL_TWO_SIDES_ARCHIVE, CYLINDER_WEIGHTED_SPATIAL_TWO_SIDES,
    CYLINDER_WEIGHTED_SPATIAL_SIDE_RIM_ARCHIVE, CYLINDER_WEIGHTED_SPATIAL_SIDE_RIM,
    CYLINDER_WEIGHTED_SPATIAL_CORNER_ARCHIVE, CYLINDER_WEIGHTED_SPATIAL_CORNER,
    CYLINDER_WEIGHTED_EXTENDED_CORNER_ARCHIVE, CYLINDER_WEIGHTED_EXTENDED_CORNER_MODES,
    CYLINDER_WEIGHTED_SPATIAL_TWO_RIMS_ARCHIVE, CYLINDER_WEIGHTED_SPATIAL_TWO_RIMS,
    CYLINDER_SPATIAL_SPLINE_CLAMP, CYLINDER_SPATIAL_SPLINE_CLAMP_ARCHIVE,
    CYLINDER_SPATIAL_SPLINE_TWO_RIMS, CYLINDER_SPATIAL_SPLINE_TWO_RIMS_ARCHIVE,
    CYLINDER_SPATIAL_SPLINE_SIDE, CYLINDER_SPATIAL_SPLINE_SIDE_ARCHIVE,
    CYLINDER_SPATIAL_SPLINE_TWO_SIDES, CYLINDER_SPATIAL_SPLINE_TWO_SIDES_ARCHIVE,
    CYLINDER_SPATIAL_SPLINE_SIDE_RIM, CYLINDER_SPATIAL_SPLINE_SIDE_RIM_ARCHIVE,
    CYLINDER_SPATIAL_SPLINE_CORNER, CYLINDER_SPATIAL_SPLINE_CORNER_ARCHIVE,
    CYLINDER_SPATIAL_SPLINE_TWO_CORNERS, CYLINDER_SPATIAL_SPLINE_TWO_CORNERS_ARCHIVE,
    CYLINDER_SPATIAL_SPLINE_CORNER_TWO_SIDES, CYLINDER_SPATIAL_SPLINE_CORNER_TWO_SIDES_ARCHIVE,
    CYLINDER_SPATIAL_SPLINE_CORNER_TWO_RIMS, CYLINDER_SPATIAL_SPLINE_CORNER_TWO_RIMS_ARCHIVE,
)
from UI.model.sketch_spline_cylinder_side import SPLINE_CYLINDER_GENERATOR_ARCHIVE, SPLINE_CYLINDER_GENERATOR_MODES
from UI.model.sketch_spline_cylinder_rim import (
    SPLINE_CYLINDER_RIM_ARCHIVE, SPLINE_CYLINDER_FULL_RIM_MODES,
    SPLINE_CYLINDER_SECTOR_RIM_ARCHIVE, SPLINE_CYLINDER_SECTOR_RIM_MODES,
    SPLINE_CYLINDER_SIDE_CLAMP_ARCHIVE, SPLINE_CYLINDER_SIDE_CLAMP_MODES,
    SPLINE_CYLINDER_BOTH_SIDES_ARCHIVE, SPLINE_CYLINDER_BOTH_SIDES_MODES,
)
from UI.model.sketch_spline_round_closest import PLANAR_SPLINE_ROUND_MODES,PLANAR_SPLINE_ROUND_ARCHIVE
from UI.model.sketch_polygon_closest import PLANAR_POLYGON_CLOSEST, PLANAR_POLYGON_CLOSEST_ARCHIVE
from UI.model.solid_sweep_translation import TRANSLATION_ARCHIVE, TRANSLATION_MODE
from UI.model.sketch_annulus_closest import PLANAR_ANNULUS_CLOSEST, PLANAR_ANNULUS_CLOSEST_ARCHIVE
from UI.model.sketch_surface_intersections import FREEFORM_SECTION_ARCHIVE, FREEFORM_SECTION_KINDS, GENERATED_SECTION_ARCHIVE, GENERATED_SECTION_KINDS
from UI.model.project_to_surface import FREEFORM_SECTION_MODES, GENERATED_SECTION_MODES

from UI.model.sketch_tilted_ellipse_cylinder import (
    TILTED_ELLIPSE_CYLINDER_ARCHIVE, TILTED_ELLIPSE_CYLINDER_CLOSEST,
    TILTED_ELLIPSE_CYLINDER_SECTOR_ARCHIVE, TILTED_ELLIPSE_CYLINDER_SECTOR_CLOSEST,
    TILTED_ELLIPSE_SECTOR_SIDE_ARCHIVE, TILTED_ELLIPSE_SECTOR_SIDE_CLOSEST,
    TILTED_ELLIPSE_SECTOR_BOTH_SIDES_ARCHIVE, TILTED_ELLIPSE_SECTOR_BOTH_SIDES_CLOSEST,
    TILTED_ELLIPSE_CYLINDER_RIMS_ARCHIVE, TILTED_ELLIPSE_CYLINDER_RIMS_CLOSEST,
    TILTED_CLOSED_ELLIPSE_CYLINDER_RIMS_ARCHIVE, TILTED_CLOSED_ELLIPSE_CYLINDER_RIMS_CLOSEST,
    TILTED_ELLIPSE_SECTOR_AXIAL_RIMS_ARCHIVE, TILTED_ELLIPSE_SECTOR_AXIAL_RIMS_CLOSEST,
    TILTED_ELLIPSE_SECTOR_CORNERS_ARCHIVE, TILTED_ELLIPSE_SECTOR_CORNERS_CLOSEST,
    TILTED_ELLIPSE_SINGLE_RIM_ARCHIVE, TILTED_ELLIPSE_SINGLE_RIM_MODES,
)
from UI.model.sketch_ellipse_cylinder_closest import (
    ECCENTRIC_CIRCLE_CYLINDER_CLOSEST, ELLIPTICAL_CLOSEST_ARCHIVE, ELLIPTICAL_CYLINDER_CLOSEST,
    CONIC_CYLINDER_COVERAGE_ARCHIVE, FULL_CONIC_CYLINDER_COVERAGE_MODES,
    CONIC_SECTOR_COVERAGE_ARCHIVE, CONIC_SECTOR_COVERAGE_MODES,
)
from UI.model.component_sketch_scope import COMPONENT_SKETCH_ARCHIVE_VERSION, read_sketch_scope
from UI.model.modeling_orientation import ORIENTED_VIEWCUBE_ARCHIVE_VERSION, validate_cube_front
from UI.model.design_intent import (
    ASSEMBLY_DESIGN, DESIGN_INTENT_ARCHIVE_VERSION, HYBRID_DESIGN, validate_design_intent,
)
from UI.model.face_appearance import validate_face_appearances
from UI.model.surface_analysis import has_custom_zebra_manifest, has_environment_analysis_manifest
from UI.model.sketch_fit_insert import has_sketch_fit_insert_manifest
from UI.model.sketch_fit_tangent import has_sketch_fit_end_tangent_manifest
from UI.model.sketch_fit_geometry import MIXED_FIT_HANDLES_ARCHIVE, has_mixed_fit_handles
from UI.model.freeform_surface_offset import FREEFORM_OFFSET_ARCHIVE, FREEFORM_OFFSET_KIND
from UI.model.freeform_surface_thicken import FREEFORM_THICKEN_ARCHIVE, FREEFORM_THICKEN_KIND
from UI.model.sketch_fit_interior import has_interior_fit_tangent_manifest
from UI.model.sketch_fit_curvature import has_fit_curvature_manifest
from UI.model.surface_analysis import has_mean_curvature_manifest
from UI.model.body_material import has_material_base_color
from UI.model.planar_image_pattern import has_face_image_pattern
from UI.model.cylindrical_appearance_pattern import CYLINDER_PATTERN_ARCHIVE_VERSION, has_cylinder_pattern_manifest
from UI.model.section_analysis import SECTION_SUPPORT_ARCHIVE_VERSION, has_section_support_manifest
from UI.model.round_appearance_pattern import ROUND_PATTERN_ARCHIVE_VERSION, has_new_round_pattern_manifest
from UI.model.toroidal_surface_tools import TOROIDAL_SPLIT_TOOL, TORUS_SURFACE_ARCHIVE_VERSION
from UI.model.sketch_fit_periodic import has_periodic_fit_spline_manifest
from UI.model.sketch_fit_periodic_tangent import PERIODIC_FIT_TANGENTS_ARCHIVE, has_periodic_fit_tangents_manifest
from UI.model.sketch_fit_periodic_curvature import PERIODIC_FIT_CURVATURES_ARCHIVE, has_periodic_fit_curvatures_manifest
from UI.model.path_pattern import PATH_DIRECTION_PATTERN_KIND
from UI.model.body_pattern import BODY_PATTERN_KINDS, BODY_PATTERN_OPTIONS
from UI.model.canvas_image import CanvasImage, has_canvas_placement_manifest
from UI.model.construction_geometry import has_v43_construction_manifest
from UI.model.thin_tangent_chain import has_v44_thin_chain_manifest
from UI.model.extrude_cut_scope import has_v44_extrude_options
from UI.model.sketch_loft import has_v46_loft_options
from UI.model.sketch_pipe import PIPE_KIND
from UI.model.hole_planar_limit import PLANAR_HOLE_LIMIT_ARCHIVE, uses_planar_hole_options
from UI.model.rule_fillet import MIXED_RULE_ARCHIVE, mixed_rule_used
from UI.model.split_body_mixed_batch import MIXED_BATCH_VERSION, mixed_batch_used
from UI.model.split_face_groups import SPLIT_FACE_GROUPS, SPLIT_FACE_GROUPS_VERSION
from UI.model.move_curved_blind_pockets import MOVE_CURVED_BLIND_POCKETS,MOVE_CURVED_BLIND_ARCHIVE,MOVE_CURVED_BLIND_GROUPS,MOVE_CURVED_BLIND_GROUPS_ARCHIVE
from UI.model.move_blind_pockets import MOVE_BLIND_POCKETS,MOVE_BLIND_POCKETS_ARCHIVE,MOVE_BLIND_POCKET_GROUPS,MOVE_BLIND_POCKET_GROUPS_ARCHIVE
from UI.model.heal_partitioned_mouth import HEAL_PARTITIONED_MOUTHS,HEAL_PARTITIONED_MOUTHS_ARCHIVE
from UI.model.heal_blind_pockets import (
    HEAL_BLIND_POCKETS, HEAL_BLIND_POCKETS_VERSION, HEAL_CURVED_MOUTHS, HEAL_CURVED_MOUTHS_VERSION,
)
from UI.model.tilted_prismatic_cap import TILTED_CAP_REPLACEMENT, TILTED_CAP_REPLACEMENT_VERSION
from UI.model.combine_body_batch import COMBINE_BODY_BATCH, COMBINE_BODY_BATCH_VERSION
from UI.model.combine_body_groups import COMBINE_BODY_GROUPS, COMBINE_BODY_GROUPS_VERSION
from UI.model.boundary_fill_analytic import BOUNDARY_ANALYTIC_REVIEW, BOUNDARY_ANALYTIC_VERSION
from UI.model.boundary_fill_tool_options import BOUNDARY_TOOL_OPTIONS, BOUNDARY_TOOL_OPTIONS_VERSION
from UI.model.convex_shell_walls import SHELL_FACE_WALLS, SHELL_FACE_WALLS_VERSION
from UI.model.move_face_groups import (
    MOVE_FACE_GROUPS, MOVE_FACE_GROUPS_VERSION, MOVE_OPENING_GROUPS, MOVE_OPENING_GROUPS_VERSION,
)
from UI.model.move_axial_caps import MOVE_AXIAL_CAPS, MOVE_AXIAL_CAPS_ARCHIVE
from UI.model.move_prismatic_ends import MOVE_PRISMATIC_ENDS, MOVE_PRISMATIC_ENDS_ARCHIVE
from UI.model.move_round_ends import MOVE_ROUND_ENDS, MOVE_ROUND_ENDS_ARCHIVE
from UI.model.move_mixed_ends import MOVE_MIXED_ENDS, MOVE_MIXED_ENDS_ARCHIVE
from UI.model.dual_prismatic_caps import DUAL_CAP_REPLACEMENT, DUAL_CAP_REPLACEMENT_VERSION
from UI.model.split_body_mixed import NATIVE_GENERATED_EXTENT_ROW, NATIVE_SPLINE_RANGE_ROW
from UI.model.hinged_split_tool import (
    HINGED_SHEET_ROW, HINGED_SINGLE_ARCHIVE, HINGED_SPLIT_ARCHIVE, hinged_single_tool_used,
)
from UI.model.split_body_native_partition import (
    NATIVE_BATCH_GENERATED_EXTENT_VERSION, NATIVE_BATCH_SPLINE_RANGE_VERSION, NATIVE_SPLIT_REVIEW_VERSION,
    native_batch_extension_used, native_review_used,
)
from UI.model.prismatic_side_walls import PRISMATIC_SIDE_WALLS, PRISMATIC_SIDE_WALLS_VERSION
from UI.model.full_round_tapered import TAPERED_FULL_ROUND_VERSION, tapered_full_round_used
from UI.model.draft_face_angles import DRAFT_FACE_ANGLES, DRAFT_FACE_ANGLES_VERSION
from UI.model.round_shell_walls import ROUND_SHELL_WALLS, ROUND_SHELL_WALLS_VERSION
from UI.model.draft_round_pair import ROUND_PAIR_ANGLES, ROUND_PAIR_ANGLES_VERSION
from UI.model.boundary_fill_groups import BOUNDARY_FILL_GROUPS, BOUNDARY_FILL_GROUPS_VERSION
from UI.model.split_face_tool_options import SPLIT_FACE_TOOL_OPTIONS_VERSION
from UI.model.split_face_complete_surface import COMPLETE_SURFACE_SPLIT, COMPLETE_SURFACE_SPLIT_VERSION
from UI.model.sketch_dimensions import (
    ANGULAR_ADJACENT_ARCHIVE, ANGULAR_LABEL_ADJACENT, ANGULAR_LABEL_RADIUS,
    ANGULAR_LABEL_RADIUS_ARCHIVE, ANGULAR_LABEL_RAYS, RADIAL_REFERENCE_DISPLAY,
    RADIAL_REFERENCE_DISPLAY_ARCHIVE, validate_angular_label_placement,
)
from UI.model.advanced_solid_offsets import ADVANCED_SOLID_OFFSETS, ADVANCED_SOLID_OFFSETS_VERSION
from UI.model.advanced_seam_domains import HEAL_ADVANCED_PARTITIONS, HEAL_ADVANCED_PARTITIONS_VERSION
from UI.model.cone_line_projection import (
    CONE_VECTOR_LINK_VERSION,CONE_VECTOR_SPLIT,CONE_VECTOR_SPLIT_VERSION,VECTOR_CONE_MODES,
)
from UI.model.split_face_projected_edges import (
    CLIP_AXIAL_SPLIT, CLIP_AXIAL_SPLIT_VERSION, CLIP_PLANAR_SPLIT, CLIP_PLANAR_SPLIT_VERSION,
    EXTENDED_ROUND_SPLIT, EXTENDED_ROUND_SPLIT_VERSION,
    NATIVE_EDGE_SPLIT_VERSION, NATIVE_SPLIT_EDGE,
)
from UI.model.fillet_chord import CIRCULAR_CHORD_ARCHIVE, circular_chord_used
from UI.model.native_chord_fillet import NATIVE_CHORD_ARCHIVE,native_chord_used
from UI.model.rotational_profile_fillet import MODE_ARCHIVES, profile_archive
from UI.model.fillet_radius_law import (
    ARC_RADIUS_ARCHIVE, arc_radius_archive_used, NATIVE_RADIUS_ARCHIVE, native_radius_archive_used,
    RATIONAL_RADIUS_ARCHIVE, rational_radius_archive_used,
)
from UI.model.circular_chamfer import CIRCULAR_CHAMFER_ARCHIVE, circular_chamfer_used
from UI.model.full_round_fillet import EXTENDED_ROUND_ARCHIVE, extended_full_round_used
from UI.model.thread_stations import THREAD_STATION_ARCHIVE, uses_thread_stations
from UI.model.thread_face_sets import THREAD_SET_ARCHIVE, thread_face_set_used
from UI.model.hole_rims import HOLE_RIMS_ARCHIVE, hole_rim_record_present
from UI.model.hole_round_limit import ROUND_HOLE_LIMIT_ARCHIVE, uses_round_hole_limit
from UI.model.hole_position_refs import HOLE_REFERENCE_ARCHIVE, circular_hole_archive_used
from UI.model.sweep_model_rail import (
    CIRCULAR_CHAIN_ARCHIVE, CIRCULAR_RAIL, MODEL_GUIDE_ARCHIVE, MODEL_GUIDE_RAIL,
    CLOSED_CIRCULAR_RAIL_ARCHIVE, circular_chain_archive_used, validate_model_guide,
    validate_closed_circular_rail,
)
from UI.model.sweep_planar_normal_rail import PLANAR_NORMAL_RAIL_ARCHIVE, validate_planar_normal_rail
from UI.model.sweep_synchronized_curved_rail import SYNCHRONIZED_CURVED_RAIL_ARCHIVE, synchronized_rail_mode
from UI.model.sweep_curved_rail import (
    CURVED_RAIL_SCALE, CURVED_RAIL_SCALE_ARCHIVE, SPATIAL_RAIL_ROTATION_ARCHIVE, validate_spatial_rail_rotation,
)
from UI.model.direct_document_mode import DIRECT_DOCUMENT_ARCHIVE,validate_direct_document_archive
from UI.model.component_extrude_scope import COMPONENT_EXTRUDE_ARCHIVE,component_extrude_archive_used
from UI.model.component_multi_profile_extrude import OWNED_EXTRUDE_PROFILES_ARCHIVE, owned_extrude_profiles_archive_used
from UI.model.component_coil_scope import COMPONENT_COIL_ARCHIVE,component_coil_archive_used
from UI.model.component_split_face_scope import COMPONENT_SPLIT_FACE_ARCHIVE, component_split_face_archive_used
from UI.model.component_split_planes import COMPONENT_SPLIT_PLANES_ARCHIVE, component_split_planes_archive_used
from UI.model.component_split_scope import COMPONENT_SPLIT_ARCHIVE, component_split_archive_used
from UI.model.component_combine_multi import COMPONENT_COMBINE_MULTI_ARCHIVE, component_combine_multi_archive_used
from UI.model.component_combine_scope import COMPONENT_COMBINE_ARCHIVE, component_combine_archive_used
from UI.model.component_pipe_scope import COMPONENT_PIPE_ARCHIVE,component_pipe_archive_used
from UI.model.component_sweep_scope import COMPONENT_SWEEP_ARCHIVE,component_sweep_archive_used
from UI.model.component_loft_scope import COMPONENT_LOFT_ARCHIVE,component_loft_archive_used
from UI.model.component_revolve_scope import COMPONENT_REVOLVE_ARCHIVE,component_revolve_archive_used
from UI.model.generated_split_tool import GENERATED_SPLIT_ARCHIVE, HOLED_SPLINE_SPLIT_ARCHIVE, generated_split_archive_used
from UI.model.generated_split_projection import GENERATED_VECTOR_SPLIT,GENERATED_VECTOR_SPLIT_ARCHIVE,GENERATED_CLOSEST_SPLIT
from UI.model.spline_iso_vector import (
    RATIONAL_SPLINE_SPLIT, RATIONAL_SPLINE_SPLIT_ARCHIVE, SPLINE_ISO_SPLIT, SPLINE_ISO_SPLIT_ARCHIVE,
    CONIC_OPENING_SPLIT_CHARTS, CONIC_SPLINE_OPENINGS_ARCHIVE, CONIC_SPLINE_SPLIT, CONIC_SPLINE_SPLIT_ARCHIVE,
    CURVES_SPLINE_OPENINGS_ARCHIVE, CURVES_SPLINE_OPENINGS_SPLIT, WEIGHTED_SPLINE_SPLIT, WEIGHTED_SPLINE_SPLIT_ARCHIVE,
)
from UI.model.component_datum_scope import (
    COMPONENT_DATUM_ARCHIVE, NESTED_COMPONENT_DATUM_ARCHIVE, component_datum_archive_used,
    nested_component_datum_archive_used,
)
from UI.model.sweep_guide_certificate import CERTIFIED_GUIDE_SURFACE, exact_guide_ref
from UI.model.sweep_interior_guide import INTERIOR_GUIDE_ARCHIVE,interior_guide_archive_used
from UI.model.sweep_round_guide_path import ROUND_GUIDE_PATH_ARCHIVE, round_guide_path_archive_used
from UI.model.sweep_surface_guide import INDEPENDENT_GUIDE_ARCHIVE, independent_guide_archive_used
from UI.model.sweep_surface_isopath import ISO_GUIDE_PATH_ARCHIVE, iso_guide_path_archive_used
from UI.model.sketch_sweep import RAIL_PREFIX, SOLID_PATH_CHAIN, has_v45_sweep_options
from UI.model.surface_body import SURFACE_PATH_FRACTION
from UI.model.component_graph import (AS_BUILT_JOINT_KIND, ASSEMBLY_JOINT_KINDS, BALL_JOINT_KIND, CYLINDRICAL_JOINT_KIND, PIN_SLOT_JOINT_KIND, PLANAR_JOINT_KIND, REVOLUTE_JOINT_KIND, RIGID_GROUP_KIND, RIGID_JOINT_KIND,
                                      DETACHED_KIND, EXTERNAL_KIND, LINKED_KIND, REMOVE_KIND, REMOVE_MEMBER_KIND, SLIDER_JOINT_KIND, has_component_manifest)
from UI.model.component_placement import PLACEMENT_KIND, POSITION_SET_KIND, RIGID_POSITION_SET_KIND
from UI.model.joint_center_basis import validate_body_x
from UI.model.joint_direction import valid_direction_spec
from UI.model.rigid_joint import (JOINT_TARGET_ANGLE, JOINT_TARGET_KEYS, JOINT_TARGET_OFFSET,
                                  as_built_arguments, ball_arguments, cylindrical_arguments, pin_slot_arguments, planar_arguments, rigid_group_arguments,
                                  revolute_arguments, slider_arguments, validate_joint_target)
from UI.model.joint_origin import (JOINT_ADJUSTMENT_KEYS, JOINT_BETWEEN_FACES, JOINT_BODY_X, JOINT_CENTER_KINDS,
                                   JOINT_DIRECTION, JOINT_EDGE_INTERSECTION, JOINT_ORIGIN, JOINT_ORIGIN_KINDS,
                                   validate_joint_adjustments)
from UI.model.mesh_attachment import MESH_ATTACHMENT_ARCHIVE_VERSION, MeshAttachment, has_mesh_attachments
from UI.model.mesh_component_motion import MESH_COMPONENT_POSE, MESH_COMPONENT_POSE_ARCHIVE
from UI.model.document_mesh import (MAX_MESHES, MAX_MESH_BYTES, MAX_TRIANGLES, MeshBody, TriangleGeometry, mesh_document,
                                    mesh_entry, mesh_group_entry, mesh_manifest)

MAX_ENTRY_BYTES = 128 * 1024 * 1024
MAX_TOTAL_BYTES = 256 * 1024 * 1024
MAX_HISTORY = 100
MAX_GRAPH_HISTORY = 1000


def _uses_v16_data(manifest):
    return (has_component_manifest(manifest, (REVOLUTE_JOINT_KIND, POINT_PATCH_KIND))
            or has_rectangular_pattern_distribution_manifest(manifest))


def _uses_v17_data(manifest):
    return (has_component_manifest(manifest, (CLOSED_STITCH_KIND,))
            or has_sketch_pattern_suppression_manifest(manifest))


def _uses_v18_data(manifest):
    return has_component_manifest(manifest, (TOLERANT_OPEN_SHELL_KIND,))


def _uses_v20_data(manifest):
    view = manifest.get('view')
    return (has_component_manifest(manifest, (AS_BUILT_JOINT_KIND, CYLINDER_OFFSET_KIND))
            or has_sketch_vertex_projection_manifest(manifest)
            or isinstance(view, dict) and view.get('modeling_orientation') == 'Y up')


def _uses_v21_data(manifest):
    return (has_component_manifest(manifest, (CYLINDRICAL_JOINT_KIND, SPLIT_TRIM_SURFACE_KIND))
            or has_sketch_surface_projection_manifest(manifest))


def _uses_v26_data(manifest):
    return (has_component_manifest(manifest, (SYMMETRIC_CYLINDRICAL_THICKEN_KIND,))
            or has_sketch_text_frame_manifest(manifest))


def _uses_v27_data(manifest):
    return (has_component_manifest(manifest, (CYLINDRICAL_THICKEN_CUT_KIND,))
            or has_sketch_text_frame_alignment_manifest(manifest))


def _uses_v28_data(manifest):
    view = manifest.get('view')
    front = view.get('cube_front') if isinstance(view, dict) else None
    return (has_component_manifest(manifest, (CYLINDER_EXTEND_KIND,))
            or type(front) is int and front in (1, 2, 3))


def _uses_oriented_viewcube(manifest):
    view = manifest.get('view')
    if not isinstance(view, dict) or 'cube_front' not in view:
        return False
    front = view['cube_front']
    validate_cube_front(front)
    return isinstance(front, (list, tuple))


def _uses_v30_data(manifest):
    return (has_sketch_fit_insert_manifest(manifest)
            or has_component_manifest(manifest, (PATH_DIRECTION_PATTERN_KIND,)))


def _snapshot_graph_records(manifest):
    graphs = [manifest.get('feature_graph')]
    history = manifest.get('graph_history')
    if isinstance(history, dict):
        for slot in ('undo', 'redo'):
            records = history.get(slot)
            if isinstance(records, list):
                graphs.extend(records)
    draft = manifest.get('sketch_draft')
    if isinstance(draft, dict):
        graphs.append(draft.get('graph'))
    return graphs


def _snapshot_design_intent(manifest):
    """Keep the explicit intent consistent across the main graph and its history."""
    graphs = [record for record in _snapshot_graph_records(manifest) if isinstance(record, dict)]
    if not any('design_intent' in record for record in graphs):
        return HYBRID_DESIGN
    primary = manifest.get('feature_graph')
    if not isinstance(primary, dict):
        raise ValueError('Typed design archives require a primary feature graph.')
    value = validate_design_intent(primary.get('design_intent', HYBRID_DESIGN))
    if any(validate_design_intent(record.get('design_intent', HYBRID_DESIGN)) != value for record in graphs):
        raise ValueError('A typed design and its history must use the same design type.')
    if value == ASSEMBLY_DESIGN and (manifest.get('meshes') or manifest.get('canvas_image')
                                    or any(manifest.get('undo', ())) or any(manifest.get('redo', ()))):
        raise ValueError('Assembly Design archives cannot include authored mesh, canvas, or legacy modeling history.')
    return value


def _uses_component_sketches(manifest):
    return any(read_sketch_scope(args) is not None for args in _feature_records(manifest, 'planar_sketch'))


def _uses_component_origin_visibility(manifest):
    view = manifest.get('view')
    return (isinstance(view, dict) and 'component_origins' in view
            and bool(validate_component_origins(view['component_origins'])))


def _uses_component_opacities(manifest):
    view = manifest.get('view')
    return (isinstance(view, dict) and 'component_opacities' in view
            and bool(validate_component_opacities(view['component_opacities'])))


def _uses_typed_design_capabilities(manifest):
    if _snapshot_design_intent(manifest) != HYBRID_DESIGN:
        return True
    # External mover ownership is also available in Hybrid Design. An older
    # reader would not be able to replay that relationship even in a Hybrid.
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(steps := graph.get('features'), list):
            continue
        external = {step.get('id') for step in steps if isinstance(step, dict)
                    and isinstance(step.get('id'), str) and step.get('kind') in (EXTERNAL_KIND, DETACHED_KIND)}
        if any(isinstance(step, dict) and isinstance(kind := step.get('kind'), str)
               and kind in ASSEMBLY_JOINT_KINDS
               and isinstance(args := step.get('parameters'), dict)
               and isinstance(component := args.get('component'), str) and component in external for step in steps):
            return True
    return False


def _uses_extended_joint_limits(manifest):
    from UI.model.rigid_joint import EXTENDED_MOTION_LIMITS

    kinds = (PIN_SLOT_JOINT_KIND, PLANAR_JOINT_KIND, BALL_JOINT_KIND)
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for row in graph['features']:
            if (isinstance(row, dict) and row.get('kind') in kinds and
                    isinstance(args := row.get('parameters'), dict) and EXTENDED_MOTION_LIMITS in args):
                return True
    return False


def _assembly_context_point_count(manifest):
    from UI.model.assembly_context import CONTEXT_POINT_METHOD

    maximum = 0
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        count = sum(isinstance(row, dict) and row.get('kind') == 'datum_point'
                    and isinstance(args := row.get('parameters'), dict)
                    and args.get('method') == CONTEXT_POINT_METHOD for row in graph['features'])
        maximum = max(maximum, count)
    return maximum


def _uses_assembly_context(manifest):
    return _assembly_context_point_count(manifest) > 0

def _uses_v49_modify(manifest):
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for row in graph['features']:
            if not isinstance(row, dict):
                continue
            if row.get('kind') == 'boundary_fill':
                return True
            args = row.get('parameters')
            if isinstance(args, dict) and (
                    row.get('kind') in ('rib', 'web') and 'reinforcement' in args
                    or row.get('kind') == 'split_body' and 'surface_tool' in args
                    or row.get('kind') == 'split_face' and ('split_projection' in args or any(
                        isinstance(tool, dict) and tool.get('kind') == 'surface' for tool in args.get('tools', ())))):
                return True
    return False


def _uses_v48_edge_treatments(manifest):
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for row in graph['features']:
            if not isinstance(row, dict) or row.get('kind') not in ('fillet', 'chamfer'):
                continue
            args = row.get('parameters')
            if not isinstance(args, dict):
                continue
            if {'reviewed_edges', 'full_round_cap', 'full_round_sets', 'asymmetric_fillet', 'curvature_fillet'}.intersection(args):
                return True
            if row.get('kind') == 'chamfer' and 'corner_type' in args:
                return True
            rule = args.get('rule_fillet')
            if isinstance(rule, dict) and {'edge_type', 'operation_sets'}.intersection(rule):
                return True
            groups = args.get('edge_groups')
            if isinstance(groups, list) and any(isinstance(group, dict)
                                                and {'chord_length', 'reviewed_edges'}.intersection(group)
                                                for group in groups):
                return True
    return False


def _uses_v47_hole_options(manifest):
    from UI.model.hole_operation import HOLE_BODY_SCOPE, HOLE_PLACEMENT

    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for row in graph['features']:
            if not isinstance(row, dict) or not isinstance(args := row.get('parameters'), dict):
                continue
            if (row.get('kind') == 'hole'
                    and {'clearance', 'taper_tap', 'taper_length', HOLE_BODY_SCOPE, HOLE_PLACEMENT}.intersection(args)):
                return True
            if row.get('kind') == 'coil':
                return True
            if row.get('kind') == 'thread' and {'thread_standard', 'thread_reverse_start'}.intersection(args):
                return True
    return False


def _uses_v62_component_properties(manifest):
    from UI.model.component_graph import COMPONENT_PROPERTIES

    return any(isinstance(row, dict) and row.get('kind') == 'component_create'
               and isinstance(args := row.get('parameters'), dict) and COMPONENT_PROPERTIES & args.keys()
               for graph in _snapshot_graph_records(manifest)
               if isinstance(graph, dict) and isinstance(graph.get('features'), list)
               for row in graph['features'])


def _uses_v60_model_dimension_links(manifest):
    from UI.model.model_dimension_links import ALIASES, BINDINGS

    return any(isinstance(row, dict) and isinstance(args := row.get('parameters'), dict)
               and (ALIASES in args or BINDINGS in args)
               for graph in _snapshot_graph_records(manifest)
               if isinstance(graph, dict) and isinstance(graph.get('features'), list)
               for row in graph['features'])


def _uses_v59_text_user_parameters(manifest):
    return any(isinstance(graph, dict) and isinstance(parameters := graph.get('parameters'), dict)
               and any(isinstance(value, dict) for value in parameters.values())
               for graph in _snapshot_graph_records(manifest))


def _uses_v58_quantity_expressions(manifest):
    from UI.model.expressions import uses_quantity_syntax

    plain_text = {'name', 'text', 'label', 'comment', 'description', 'font_family'}

    def contains(values):
        # Iterate JSON tokens without recursing into arbitrary feature payloads.
        pending = [values]
        while pending:
            value = pending.pop()
            if isinstance(value, dict):
                pending.extend(token for key, token in value.items() if key not in plain_text)
            elif isinstance(value, (list, tuple)):
                pending.extend(value)
            elif uses_quantity_syntax(value):
                return True
        return False

    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict):
            continue
        parameters = graph.get('parameters')
        if isinstance(parameters, dict) and any(uses_quantity_syntax(value) for value in parameters.values()):
            return True
        features = graph.get('features')
        if isinstance(features, list) and any(isinstance(row, dict) and contains(row.get('parameters'))
                                             for row in features):
            return True
    return False


def _uses_v57_native_emboss(manifest):
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for row in graph['features']:
            if (isinstance(row, dict) and row.get('kind') == 'emboss'
                    and isinstance(args := row.get('parameters'), dict) and 'native_emboss' in args):
                return True
    return False


def _uses_v56_mirror(manifest):
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for row in graph['features']:
            if not isinstance(row, dict):
                continue
            if row.get('kind') in ('construction_mirror', 'material_mirror'):
                return True
            if (row.get('kind') in ('datum_plane', 'datum_axis', 'datum_point')
                    and isinstance(args := row.get('parameters'), dict)
                    and args.get('method') == 'construction_mirror_instance'):
                return True
    return False


def _uses_v55_construction_pattern(manifest):
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for row in graph['features']:
            if not isinstance(row, dict):
                continue
            if row.get('kind') == 'construction_pattern':
                return True
            if (row.get('kind') in ('datum_plane', 'datum_axis', 'datum_point')
                    and isinstance(args := row.get('parameters'), dict)
                    and args.get('method') == 'construction_pattern_instance'):
                return True
    return False


def _uses_v54_feature_pattern(manifest):
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for row in graph['features']:
            if isinstance(row, dict) and row.get('kind') == 'feature_pattern':
                if isinstance(args := row.get('parameters'), dict) and 'ordered_pattern' in args:
                    return True
    return False


def _uses_v53_body_pattern(manifest):
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for row in graph['features']:
            if isinstance(row, dict) and row.get('kind') in BODY_PATTERN_KINDS:
                if isinstance(args := row.get('parameters'), dict) and BODY_PATTERN_OPTIONS in args:
                    return True
    return False


def _uses_v51_align(manifest):
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for row in graph['features']:
            if not isinstance(row, dict) or row.get('kind') != 'move':
                continue
            args = row.get('parameters')
            if isinstance(args, dict):
                destination = args.get('align_destination')
                if ({'align_mode', 'align_roll'} & args.keys() or isinstance(destination, dict)
                        and destination.get('kind') in ('align_world', 'align_datum')):
                    return True
    return False


def _uses_v31_data(manifest):
    if has_sketch_fit_end_tangent_manifest(manifest):
        return True
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for item in graph['features']:
            if not isinstance(item, dict) or item.get('kind') != 'move':
                continue
            params = item.get('parameters')
            if isinstance(params, dict) and any(isinstance(params.get(key), dict)
                                               and params[key].get('kind') == 'edge'
                                               for key in ('align_origin', 'align_destination')):
                return True
    return False


def _uses_arc_tangent_dimension(manifest):
    from UI.model.constraints import ARC_TANGENT_DIMENSIONS
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for item in graph['features']:
            if not isinstance(item, dict) or item.get('kind') != 'planar_sketch':
                continue
            params = item.get('parameters')
            entries = params.get('constraints') if isinstance(params, dict) else None
            if isinstance(entries, list) and any(
                    isinstance(entry, dict) and isinstance(entry.get('kind'), str)
                    and entry['kind'] in ARC_TANGENT_DIMENSIONS for entry in entries):
                return True
    return False


def _write_shape(shape):
    stream = io.BytesIO()
    if not cad.export_brep(shape, stream):
        raise ValueError('Unable to serialize solid geometry.')
    return stream.getvalue()


def _read_shape(data):
    raw = TopoDS_Shape()
    BRepTools.Read_s(raw, io.BytesIO(data), BRep_Builder())
    if raw.IsNull():
        raise ValueError('Invalid solid geometry in snapshot.')
    kind = raw.ShapeType()
    if kind == TopAbs_SOLID:
        shape = cad.Solid(TopoDS.Solid_s(raw))
    elif kind == TopAbs_COMPOUND:
        shape = cad.Compound(TopoDS.Compound_s(raw))
    elif kind == TopAbs_COMPSOLID:
        shape = cad.Compound(list(cad.Compound(raw).solids()))
    else:
        raise ValueError('Snapshot geometry is not a solid or compound.')
    # A frozen STEP feature is decoded again when its graph is opened.
    # Run the same full BRepCheck with parallelism enabled from the start.
    from UI.model.solid_topology import valid_assembly
    if not (bodies := shape.solids()) or not valid_assembly(shape, len(bodies)):
        raise ValueError('Snapshot contains invalid or empty solid geometry.')
    return shape


def _joint_frame_capabilities(manifest):
    from UI.model.motion_link import read_motion_link
    from UI.model.rigid_joint import MOTION_LINK_KIND

    graphs = [manifest.get('feature_graph')]
    history = manifest.get('graph_history')
    if isinstance(history, dict):
        for key in ('undo', 'redo'):
            if isinstance(history.get(key), list):
                graphs.extend(history[key])
    draft = manifest.get('sketch_draft')
    if isinstance(draft, dict):
        graphs.append(draft.get('graph'))
    adjustments = direction = body_lock = multiple_rigid = target_adjustment = False
    for graph in graphs:
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        joint_count = 0
        for feature in graph['features']:
            if isinstance(feature, dict) and feature.get('kind') == MOTION_LINK_KIND:
                read_motion_link(feature.get('parameters'))
            if isinstance(feature, dict) and feature.get('kind') == REVOLUTE_JOINT_KIND:
                revolute_arguments(feature.get('parameters'))
            if isinstance(feature, dict) and feature.get('kind') == SLIDER_JOINT_KIND:
                slider_arguments(feature.get('parameters'))
            if isinstance(feature, dict) and feature.get('kind') == AS_BUILT_JOINT_KIND:
                as_built_arguments(feature.get('parameters'))
            if isinstance(feature, dict) and feature.get('kind') == CYLINDRICAL_JOINT_KIND:
                cylindrical_arguments(feature.get('parameters'))
            if isinstance(feature, dict) and feature.get('kind') == PIN_SLOT_JOINT_KIND:
                pin_slot_arguments(feature.get('parameters'))
            if isinstance(feature, dict) and feature.get('kind') == RIGID_GROUP_KIND:
                rigid_group_arguments(feature.get('parameters'))
            if isinstance(feature, dict) and feature.get('kind') == BALL_JOINT_KIND:
                ball_arguments(feature.get('parameters'))
            if isinstance(feature, dict) and feature.get('kind') == PLANAR_JOINT_KIND:
                planar_arguments(feature.get('parameters'))
            if isinstance(feature, dict) and feature.get('kind') == RIGID_JOINT_KIND:
                joint_count += 1
                args = feature.get('parameters')
                if isinstance(args, dict) and JOINT_TARGET_KEYS.intersection(args):
                    validate_joint_target(args.get('mode', 'aligned'), args.get(JOINT_TARGET_OFFSET, (0., 0., 0.)),
                                          args.get(JOINT_TARGET_ANGLE, 0.))
                    target_adjustment = True
            if not isinstance(feature, dict) or feature.get('kind') not in JOINT_ORIGIN_KINDS:
                continue
            parameters = feature.get('parameters')
            if not isinstance(parameters, dict):
                continue
            if JOINT_ADJUSTMENT_KEYS.intersection(parameters):
                validate_joint_adjustments(parameters)
                adjustments = True
            if JOINT_DIRECTION in parameters:
                valid_direction_spec(parameters[JOINT_DIRECTION], feature.get('input_id'))
                direction = True
            if JOINT_BODY_X in parameters:
                if feature['kind'] not in JOINT_CENTER_KINDS or JOINT_DIRECTION in parameters:
                    raise ValueError('Invalid body-attached Joint Origin.')
                validate_body_x(parameters[JOINT_BODY_X])
                body_lock = True
        multiple_rigid = multiple_rigid or joint_count > 1
    return adjustments, direction, body_lock, multiple_rigid, target_adjustment


def _uses_derive_parameters(manifest):
    return any(PARAMETER_LINKS in args for kind in DERIVE_LINK_KINDS
               for args in _feature_records(manifest, kind))


def _feature_records(manifest, kind):
    for graph in _snapshot_graph_records(manifest):
        if isinstance(graph, dict) and isinstance(graph.get('features'), list):
            for step in graph['features']:
                if (isinstance(step, dict) and step.get('kind') == kind
                        and isinstance(args := step.get('parameters'), dict)):
                    yield args




def _uses_angular_label_radius(manifest):
    used = False
    for args in _feature_records(manifest, 'planar_sketch'):
        rows = args.get('constraints')
        if not isinstance(rows, list):
            continue
        for row in rows:
            if isinstance(row, dict) and (ANGULAR_LABEL_RADIUS in row or ANGULAR_LABEL_RAYS in row):
                validate_angular_label_placement(row)
                used = True
    return used


def _uses_adjacent_angular_label(manifest):
    return any(ANGULAR_LABEL_ADJACENT in row for args in _feature_records(manifest, 'planar_sketch')
               for row in (args.get('constraints') if isinstance(args.get('constraints'), list) else ())
               if isinstance(row, dict))


from UI.model.sketch_polygon_constraint import ODD_POLYGON_DIAMETER_ARCHIVE, POLYGON_DIAMETERS


def _uses_odd_polygon_diameter(manifest):
    for args in _feature_records(manifest, 'planar_sketch'):
        rows = args.get('constraints')
        if isinstance(rows, list) and any(isinstance(row, dict) and isinstance(row.get('kind'), str)
                                          and row['kind'] in POLYGON_DIAMETERS for row in rows):
            return True
    return False


def _uses_radial_reference_display(manifest):
    for args in _feature_records(manifest, 'planar_sketch'):
        rows = args.get('constraints')
        if isinstance(rows, list) and any(isinstance(row, dict) and RADIAL_REFERENCE_DISPLAY in row for row in rows):
            return True
    return False


def _uses_polygon_wall_support(manifest):
    used = False
    for args in _feature_records(manifest, 'loft'):
        used |= bool(polygon_wall_records(args))
    return used


def _uses_polygon_direction(manifest):
    used = False
    for args in _feature_records(manifest, 'loft'):
        used |= validate_polygon_direction(args)
    return used


def _uses_concentric_profile_identity(manifest, *, ellipse=False):
    from UI.model.profile_identity import has_radius_source_boundary, has_ellipse_source_boundary

    test_boundary = has_ellipse_source_boundary if ellipse else has_radius_source_boundary

    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict):
            continue
        pending = graph.get('features', [])
        if not isinstance(pending, list):
            continue
        nodes = list(pending)
        while nodes:
            data = nodes.pop()
            if isinstance(data, dict):
                if test_boundary(data.get('profile_key')):
                    return True
                nodes.extend(x for x in data.values() if isinstance(x, (list, dict)))
            elif isinstance(data, list):
                nodes.extend(x for x in data if isinstance(x, (list, dict)))
    return False

def _uses_mixed_rule(manifest):
    used = False
    for args in _feature_records(manifest, 'fillet'):
        used |= mixed_rule_used(args)
    return used


def _uses_circular_chord(manifest):
    used = False
    for args in _feature_records(manifest, 'fillet'):
        used |= circular_chord_used(args)
    return used


def _uses_arc_radius(manifest):
    used = False
    for args in _feature_records(manifest, 'fillet'):
        used |= arc_radius_archive_used(args)
    return used


def _uses_native_chord(manifest):
    used=False
    for args in _feature_records(manifest,'fillet'):
        used|=native_chord_used(args)
    return used


def _uses_synchronized_rail(manifest):
    return any(synchronized_rail_mode(args) is not None for args in _feature_records(manifest, 'sweep'))


def _uses_exact_parallel_twist(manifest):
    return any(exact_parallel_twist_used(args) for args in _feature_records(manifest, 'sweep'))


def _round_profile_archive(manifest):
    return max((profile_archive(args) for args in _feature_records(manifest, 'fillet')), default=0)


def _uses_rational_radius(manifest):
    return any(rational_radius_archive_used(args) for args in _feature_records(manifest, 'fillet'))


def _uses_native_radius(manifest):
    used=False
    for args in _feature_records(manifest,'fillet'):
        used|=native_radius_archive_used(args)
    return used


def _uses_circular_chamfer(manifest):
    used = False
    for args in _feature_records(manifest, 'chamfer'):
        used |= circular_chamfer_used(args)
    return used


def _uses_extended_round(manifest):
    used = False
    for args in _feature_records(manifest, 'fillet'):
        used |= extended_full_round_used(args)
    return used


def _uses_thread_stations(manifest):
    used = False
    for args in _feature_records(manifest, 'thread'):
        used |= uses_thread_stations(args)
    return used


def _uses_thread_face_sets(manifest):
    used = False
    for args in _feature_records(manifest, 'thread'):
        used |= thread_face_set_used(args)
    return used


def _uses_planar_hole_options(manifest):
    used = False
    for args in _feature_records(manifest, 'hole'):
        used |= uses_planar_hole_options(args)
    return used


def _uses_hole_rims(manifest):
    used = False
    for args in _feature_records(manifest, 'hole'):
        used |= hole_rim_record_present(args)
    return used


def _uses_round_hole_limit(manifest):
    used = False
    for args in _feature_records(manifest, 'hole'):
        used |= uses_round_hole_limit(args)
    return used


def _uses_circular_hole_reference(manifest):
    used = False
    for args in _feature_records(manifest, 'hole'):
        used |= circular_hole_archive_used(args)
    return used


def _uses_curved_rail_scale(manifest):
    used=False
    for args in _feature_records(manifest,'sweep'):
        if CURVED_RAIL_SCALE in args:
            if (args[CURVED_RAIL_SCALE] is not True or CIRCULAR_RAIL in args or RAIL_PREFIX in args
                    or args.get('rail_scaling') not in ('scale','stretch')
                    or not (args.get('guide') or args.get(MODEL_GUIDE_RAIL))):
                raise ValueError('Invalid exact curved rail mode.')
            used=True
    return used


def _uses_closed_circular_rail(manifest):
    used = False
    for args in _feature_records(manifest, 'sweep'):
        used |= validate_closed_circular_rail(args)
    return used


def _uses_planar_normal_rail(manifest):
    used = False
    for args in _feature_records(manifest, 'sweep'):
        used |= validate_planar_normal_rail(args)
    return used


def _uses_spatial_rail_rotation(manifest):
    used = False
    for args in _feature_records(manifest, 'sweep'):
        used |= validate_spatial_rail_rotation(args)
    return used


def _uses_circular_guide_chain(manifest):
    return any(circular_chain_archive_used(args) for args in _feature_records(manifest, 'sweep'))


def _uses_native_sweep_guide(manifest):
    used = False
    for args in _feature_records(manifest, 'sweep'):
        if MODEL_GUIDE_RAIL in args:
            validate_model_guide(args[MODEL_GUIDE_RAIL])
            used = True
        if CIRCULAR_RAIL in args:
            if args[CIRCULAR_RAIL] is not True:
                raise ValueError('Invalid synchronized circular guide mode.')
            used = True
        if CERTIFIED_GUIDE_SURFACE in args:
            if args[CERTIFIED_GUIDE_SURFACE] is not True:
                raise ValueError('Invalid exact guide trim setting.')
            exact_guide_ref(args.get('guide_surface'))
            used = True
    return used or _uses_concentric_profile_identity(manifest)

def _uses_placed_primitive(manifest):
    options = tuple(_feature_records(manifest, PLACED_PRIMITIVE_KIND))
    for args in options:
        validate_primitive_options({key: value for key, value in args.items()
                                    if key not in ('model_dimension_aliases', 'model_dimension_bindings')})
    return bool(options)


from UI.model.exact_spline_section import EXACT_SPLINE_CURTAIN_ARCHIVE, EXACT_SPLINE_CURTAIN_MODES
from UI.model.exact_affine_sketch_section import (
    EXACT_AFFINE_SKETCH_SECTION, EXACT_AFFINE_SKETCH_SECTION_ARCHIVE,
    EXACT_COMPOSED_SKETCH_SECTION, EXACT_COMPOSED_SKETCH_SECTION_ARCHIVE,
    EXACT_REDUCED_SKETCH_SECTION, EXACT_REDUCED_SKETCH_SECTION_ARCHIVE,
    EXACT_COMPOSED_EXTRUDED_SECTION, EXACT_COMPOSED_EXTRUDED_SECTION_ARCHIVE,
    EXACT_NATIVE_CHART_EXTRUDED_SECTION, EXACT_NATIVE_CHART_EXTRUDED_ARCHIVE,
    EXACT_REDUCED_EXTRUDED_SECTION, EXACT_REDUCED_EXTRUDED_SECTION_ARCHIVE,
    EXACT_ROUND_SLOT_EXTRUDED_SECTION, EXACT_ROUND_SLOT_EXTRUDED_ARCHIVE,
    EXACT_EXTRUDED_FACE_SECTION, EXACT_EXTRUDED_FACE_SECTION_ARCHIVE,
)
from UI.model.exact_spline_plane_section import (
    EXACT_SPLINE_CONVEX_PAIR_MODES, EXACT_SPLINE_FACE_PAIR_ARCHIVE, EXACT_SPLINE_REGION_PAIR_ARCHIVE,
    EXACT_SPLINE_REGION_PAIR_MODES,
)
from UI.model.exact_spline_section_openings import EXACT_OPENED_CURTAIN_ARCHIVE, EXACT_OPENED_CURTAIN_MODES
from UI.model.exact_periodic_spline_line_section import (
    EXACT_PERIODIC_SPLINE_LINE_ARCHIVE, EXACT_PERIODIC_SPLINE_LINE_SECTION,
    EXACT_PERIODIC_SPLINE_RAIL_ARCHIVE, EXACT_PERIODIC_SPLINE_RAIL_SECTION,
)
from UI.model.exact_spline_line_sketch_section import (
    EXACT_SPLINE_LINE_SKETCH_ARCHIVE, EXACT_SPLINE_LINE_SKETCH_SECTION,
    EXACT_SPLINE_LINE_RAIL_ARCHIVE, EXACT_SPLINE_LINE_RAIL_SECTION,
)
from UI.model.exact_multi_reversing_sketch_section import (
    EXACT_MULTI_PROJECTIVE_SKETCH_ARCHIVE, EXACT_MULTI_PROJECTIVE_SKETCH_SECTION,
    EXACT_MULTI_REVERSING_SKETCH_ARCHIVE, EXACT_MULTI_REVERSING_SKETCH_SECTION,
)
from UI.model.exact_paired_reversing_sketch_section import (
    EXACT_PAIRED_REVERSING_SKETCH_ARCHIVE, EXACT_PAIRED_REVERSING_SKETCH_SECTION,
    EXACT_ALIGNED_REVERSING_SKETCH_ARCHIVE, EXACT_ALIGNED_REVERSING_SKETCH_SECTION,
)
from UI.model.exact_paired_reversing_sketch_section import (
    EXACT_PIECEWISE_PROJECTIVE_SKETCH_ARCHIVE, EXACT_PIECEWISE_PROJECTIVE_SKETCH_SECTION,
    EXACT_ALIGNED_PROJECTIVE_SKETCH_ARCHIVE, EXACT_ALIGNED_PROJECTIVE_SKETCH_SECTION,
)
from UI.model.exact_projective_reversing_sketch_section import (
    EXACT_PROJECTIVE_REVERSING_SKETCH_ARCHIVE, EXACT_PROJECTIVE_REVERSING_SKETCH_SECTION,
)
from UI.model.exact_reversing_sketch_section import EXACT_REVERSING_SKETCH_ARCHIVE, EXACT_REVERSING_SKETCH_SECTION
from UI.model.tracked_two_sketch_sections import TRACKED_TWO_SKETCH_SECTION, TRACKED_TWO_SKETCH_SECTION_ARCHIVE
from UI.model.exact_matched_conic_sketch_section import (
    EXACT_MATCHED_CONIC_SKETCH_ARCHIVE, EXACT_MATCHED_CONIC_SKETCH_SECTION,
    EXACT_MATCHED_CLOSED_CONIC_SKETCH_ARCHIVE, EXACT_MATCHED_CLOSED_CONIC_SKETCH_SECTION,
    EXACT_MATCHED_MIXED_CONIC_SKETCH_ARCHIVE, EXACT_MATCHED_MIXED_CONIC_SKETCH_SECTION,
)
from UI.model.exact_open_conic_sketch_section import (
    EXACT_OPEN_CONIC_ARC_ARCHIVE, EXACT_OPEN_CONIC_ARC_SECTION, EXACT_OPEN_CONIC_RAIL_ARCHIVE, EXACT_OPEN_CONIC_RAIL_SECTION,
)
from UI.model.exact_closed_conic_sketch_section import (
    EXACT_CLOSED_CONIC_SKETCH_ARCHIVE, EXACT_CLOSED_CONIC_SKETCH_SECTION,
    EXACT_CLOSED_CONIC_RAIL_ARCHIVE, EXACT_CLOSED_CONIC_RAIL_SECTION,
)
from UI.model.exact_spline_spline_section import (
    EXACT_SPLINE_SPLINE_SECTION, EXACT_SPLINE_SPLINE_SECTION_ARCHIVE,
    EXACT_SPLINE_SPLINE_V_SECTION, EXACT_SPLINE_SPLINE_V_ARCHIVE,
    EXACT_SPLINE_SPLINE_SEAM_ARCHIVE, SPLINE_SPLINE_SEAM_MODES,
    EXACT_SPLINE_SPLINE_MIXED, EXACT_SPLINE_SPLINE_MIXED_ARCHIVE,
    EXACT_WEIGHTED_SPLINE_SPLINE_ARCHIVE, WEIGHTED_SPLINE_SPLINE_MODES,
    EXACT_DISTINCT_WEIGHT_SPLINE_ARCHIVE, DISTINCT_WEIGHT_SPLINE_MODES,
    MIXED_WEIGHT_SPLINE_ARCHIVE, MIXED_WEIGHT_SPLINE_MODES,
    WEIGHTED_SPLINE_AXIS_SWITCH, WEIGHTED_SPLINE_AXIS_SWITCH_ARCHIVE,
    WEIGHTED_SPLINE_SEAM_ARCHIVE, WEIGHTED_SPLINE_SEAM_MODES,
)
from UI.model.sketch_piecewise_cylinder_closest import PIECEWISE_CYLINDER_ARCHIVE, PIECEWISE_CYLINDER_CLOSEST
from UI.model.exact_cylinder_rail_section import CYLINDER_RAIL_ARCHIVE, CYLINDER_RAIL_SECTION
from UI.model.exact_coaxial_round_section import COAXIAL_ROUND_ARCHIVE, COAXIAL_ROUND_SECTION
from UI.model.exact_toroidal_round_section import TOROIDAL_ROUND_ARCHIVE, TOROIDAL_ROUND_SECTION
from UI.model.sketch_conic_torus_rim import (
    TORUS_CONIC_RIM_ARCHIVE, TORUS_FULL_RIM_MODES, TORUS_SECTOR_RIM_ARCHIVE, TORUS_SECTOR_RIM_MODES,
)
from UI.model.sketch_tilted_ellipse_cone import (
    TILTED_CLOSED_ELLIPSE_CONE_ARCHIVE, TILTED_CLOSED_ELLIPSE_CONE_CLOSEST,
    TILTED_ELLIPSE_CONE_MIXED, TILTED_ELLIPSE_CONE_MIXED_ARCHIVE, TILTED_CLOSED_ELLIPSE_CONE_MIXED,
    TILTED_ELLIPSE_CONE_SECTOR_ARCHIVE, TILTED_ELLIPSE_CONE_SECTOR_MODES,
    TILTED_ELLIPSE_CONE_SECTOR_SIDES, TILTED_ELLIPSE_CONE_SECTOR_SIDES_ARCHIVE,
    TILTED_ELLIPSE_CONE_SECTOR_CORNERS, TILTED_ELLIPSE_CONE_SECTOR_CORNERS_ARCHIVE,
    TILTED_ELLIPSE_CONE_SINGLE_SIDE_ARCHIVE, TILTED_ELLIPSE_CONE_SINGLE_SIDE_MODES,
    TILTED_ELLIPSE_CONE_SINGLE_SIDE_CORNERS_ARCHIVE, TILTED_ELLIPSE_CONE_SINGLE_SIDE_CORNER_MODES,
    TILTED_ELLIPSE_CONE_SECTOR_CLIPPED, TILTED_ELLIPSE_CONE_SECTOR_CLIPPED_ARCHIVE,
    TILTED_CONE_CORNER_POINT_ARCHIVE, TILTED_CONE_CORNER_POINT_MODES,
    TILTED_ELLIPSE_CONE_ARCHIVE, TILTED_ELLIPSE_CONE_CLOSEST, TILTED_ELLIPSE_CONE_RIM_ARCHIVE, TILTED_ELLIPSE_CONE_RIM_MODES,
)
from UI.model.sketch_conic_cone_rim import (
    CONE_CONIC_RIM_ARCHIVE, CONE_FULL_RIM_MODES, CONE_SECTOR_RIM_ARCHIVE, CONE_SECTOR_RIM_MODES,
)
from UI.model.sketch_conic_sphere_band import (
    CONIC_SPHERE_BAND_ARCHIVE, CONIC_SPHERE_BAND_CLOSEST,
    SPHERE_CONIC_RIM_COVERAGE_ARCHIVE, SPHERE_FULL_RIM_COVERAGE_MODES,
    SPHERE_SECTOR_RIM_COVERAGE_ARCHIVE, SPHERE_SECTOR_RIM_COVERAGE_MODES,
)
from UI.model.sketch_conic_sphere_sector import CONIC_SPHERE_SECTOR_ARCHIVE, CONIC_SPHERE_SECTOR_CLOSEST
from UI.model.sketch_central_conic_sphere import CENTRAL_CONIC_SPHERE_ARCHIVE, CENTRAL_CONIC_SPHERE_CLOSEST
from UI.model.sketch_central_spline_sphere import (
    CENTRAL_SPLINE_SPHERE_ARCHIVE, CENTRAL_SPLINE_SPHERE_CLOSEST,
    CENTRAL_SPLINE_SPHERE_TRIM_ARCHIVE, CENTRAL_SPLINE_SPHERE_TRIM_CLOSEST,
    CENTRAL_SPLINE_SPHERE_RIM_ARCHIVE, CENTRAL_SPLINE_SPHERE_FULL_RIM_MODES,
    CENTRAL_SPLINE_SPHERE_SECTOR_RIM_ARCHIVE, CENTRAL_SPLINE_SPHERE_SECTOR_RIM_MODES,
    CENTRAL_SPLINE_SPHERE_MIXED_ARCHIVE, CENTRAL_SPLINE_SPHERE_MIXED,
    CENTRAL_SPLINE_SPHERE_SECTOR_MIXED_ARCHIVE, CENTRAL_SPLINE_SPHERE_SECTOR_MIXED,
)
from UI.model.exact_conic_rail_section import CONIC_RAIL_ARCHIVE, CONIC_RAIL_SECTION
from UI.model.exact_cone_plane_ellipse import CONE_PLANE_ELLIPSE_ARCHIVE, CONE_PLANE_ELLIPSE_SECTION
from UI.model.exact_cylinder_opening_plane_section import (
    CYLINDER_OPENING_PLANE_ARCHIVE, CYLINDER_OPENING_PLANE_SECTION,
    CYLINDER_SECTOR_OPENING_PLANE_ARCHIVE, CYLINDER_SECTOR_OPENING_PLANE_SECTION,
)
from UI.model.plate_clipped_section_links import PLATE_CLIPPED_SECTOR_ARCHIVE, PLATE_CLIPPED_SECTOR_SECTION
from UI.model.cone_window_section_links import (
    CONE_WINDOW_ARCHIVE, CONE_WINDOW_SECTION, CONE_TWO_WINDOW_ARCHIVE, CONE_TWO_WINDOW_SECTION,
    CONE_CLIPPED_WINDOW_ARCHIVE, CONE_CLIPPED_WINDOW_SECTION,
    CONE_CLIPPED_TWO_WINDOW_ARCHIVE, CONE_CLIPPED_TWO_WINDOW_SECTION,
)
from UI.model.cylinder_two_window_section_links import (
    TWO_WINDOW_PLATE_ARCHIVE, TWO_WINDOW_PLATE_SECTION, TWO_WINDOW_SECTOR_ARCHIVE, TWO_WINDOW_SECTOR_SECTION,
)
from UI.model.exact_cylinder_plane_section import CYLINDER_PLANE_ARCHIVE, CYLINDER_PLANE_SECTION
from UI.model.exact_sphere_band_arcs import SPHERE_BAND_ARCS_ARCHIVE, SPHERE_BAND_ARCS_SECTION
from UI.model.sketch_rational_bezier_ray import RATIONAL_BEZIER_RAY_ARCHIVE,RATIONAL_BEZIER_RAY_MODES
from UI.model.sketch_spherical_ray import SPHERICAL_RAY_ARCHIVE,SPHERICAL_RAY_MODES
from UI.model.sketch_cylindrical_ray import (
    CYLINDRICAL_OPENING_RAY_ARCHIVE, CYLINDRICAL_OPENING_RAY_MODES, CYLINDRICAL_RAY_ARCHIVE, CYLINDRICAL_RAY_MODES,
)
from UI.model.sketch_conical_ray import (
    CONICAL_OPENING_RAY_ARCHIVE, CONICAL_OPENING_RAY_MODES, CONICAL_RAY_ARCHIVE, CONICAL_RAY_MODES,
    CONICAL_TWO_OPENING_RAY_MODES,
)
from UI.model.sketch_toroidal_ray import TOROIDAL_RAY_ARCHIVE,TOROIDAL_RAY_MODES
from UI.model.sketch_rational_bspline_ray import (
    RATIONAL_BSPLINE_RAY_ARCHIVE, RATIONAL_BSPLINE_RAY_VECTOR_MODES,
    RATIONAL_BSPLINE_RAY_AXIS_ARCHIVE, RATIONAL_BSPLINE_RAY_AXIS_MODES,
    MULTI_RECTANGULAR_BSPLINE_RAY_ARCHIVE, MULTI_RECTANGULAR_BSPLINE_RAY_VECTOR_MODES,
    MULTI_RECTANGULAR_BSPLINE_RAY_AXIS_ARCHIVE, MULTI_RECTANGULAR_BSPLINE_RAY_AXIS_MODES,
)
from UI.model.sketch_chamfered_bspline_ray import (
    CHAMFERED_BSPLINE_RAY_ARCHIVE, CHAMFERED_BSPLINE_RAY_AXIS_ARCHIVE,
    CHAMFERED_BSPLINE_RAY_AXIS_MODES, CHAMFERED_BSPLINE_RAY_VECTOR_MODES,
    OPENED_CHAMFERED_BSPLINE_RAY_ARCHIVE, OPENED_CHAMFERED_BSPLINE_RAY_AXIS_ARCHIVE,
    OPENED_CHAMFERED_BSPLINE_RAY_AXIS_MODES, OPENED_CHAMFERED_BSPLINE_RAY_VECTOR_MODES,
)
from UI.model.sketch_chamfered_bspline_point_projection import (
    CHAMFERED_RATIONAL_BSPLINE_POINT_ARCHIVE, CHAMFERED_RATIONAL_BSPLINE_POINT_MODES,
    OPENED_CHAMFERED_BSPLINE_POINT_ARCHIVE, OPENED_CHAMFERED_BSPLINE_POINT_MODES,
)
from UI.model.sketch_rational_bspline_point_projection import (
    RATIONAL_BSPLINE_POINT_ARCHIVE, RATIONAL_BSPLINE_POINT_MODES,
    OPENED_RATIONAL_BSPLINE_POINT_ARCHIVE, OPENED_RATIONAL_BSPLINE_POINT_MODES,
    DOUBLE_OPENED_RATIONAL_BSPLINE_POINT_ARCHIVE, DOUBLE_OPENED_RATIONAL_BSPLINE_POINT_MODES,
    MULTI_OPENED_RATIONAL_BSPLINE_POINT_ARCHIVE, MULTI_OPENED_RATIONAL_BSPLINE_POINT_MODES,
    OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_ARCHIVE, OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_MODES,
    MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_ARCHIVE, MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_MODES,
    RECTANGULAR_RATIONAL_BSPLINE_POINT_ARCHIVE, RECTANGULAR_RATIONAL_BSPLINE_POINT_MODES,
)
from UI.model.sketch_rational_bezier_point_projection import (
    RATIONAL_BEZIER_POINT_ARCHIVE, RATIONAL_BEZIER_POINT_MODES,
    RECTANGULAR_RATIONAL_BEZIER_POINT_ARCHIVE, RECTANGULAR_RATIONAL_BEZIER_POINT_MODES,
)
from UI.model.exact_sphere_pair_section import SPHERE_PAIR_SECTION, SPHERE_PAIR_SECTION_ARCHIVE
from UI.model.exact_spherical_patch_pair_section import (
    SPHERICAL_PATCH_PAIR_SECTION, SPHERICAL_PATCH_PAIR_SECTION_ARCHIVE,
)
from UI.model.exact_sphere_sector_arcs import SPHERE_SECTOR_ARCS_ARCHIVE, SPHERE_SECTOR_ARCS_SECTION
from UI.model.exact_sphere_plane_section import (
    SPHERE_PLANE_ARCHIVE, SPHERE_PLANE_SECTION, SPHERE_PLANE_ARCS_ARCHIVE, SPHERE_PLANE_ARCS_SECTION,
)
from UI.model.exact_torus_axial_section import (
    TORUS_AXIAL_ARCHIVE, TORUS_AXIAL_SECTION, TORUS_AXIAL_ARCS_ARCHIVE, TORUS_AXIAL_ARCS_SECTION,
)
from UI.model.exact_torus_meridian_section import (
    TORUS_MERIDIAN_ARCHIVE, TORUS_MERIDIAN_SECTION, TORUS_MERIDIAN_ARCS_ARCHIVE, TORUS_MERIDIAN_ARCS_SECTION,
)
from UI.model.exact_inclined_torus_section import (
    INCLINED_TORUS_ARCHIVE, INCLINED_TORUS_SECTION, INCLINED_TORUS_CROSSING, INCLINED_TORUS_CROSSING_ARCHIVE,
    INCLINED_TORUS_ONE_CONTACT, INCLINED_TORUS_ONE_CONTACT_ARCHIVE,
    INCLINED_TORUS_TWO_OPEN_CONTACTS, INCLINED_TORUS_TWO_OPEN_CONTACTS_ARCHIVE,
    INCLINED_TORUS_MIXED_CONTACTS, INCLINED_TORUS_MIXED_CONTACTS_ARCHIVE,
)
from UI.model.exact_open_cone_section import OPEN_CONE_ARCHIVE, OPEN_CONE_SECTION
from UI.model.exact_cross_cylinder_section import (
    CROSS_CYLINDER_ARCHIVE, CROSS_CYLINDER_SECTION, OBLIQUE_CROSS_CYLINDER_ARCHIVE, OBLIQUE_CROSS_CYLINDER_SECTION,
)
from UI.model.sketch_piecewise_cone_closest import PIECEWISE_CONE_ARCHIVE, PIECEWISE_CONE_CLOSEST
from UI.model.sketch_piecewise_sphere_closest import PIECEWISE_SPHERE_ARCHIVE, PIECEWISE_SPHERE_CLOSEST
from UI.model.sketch_piecewise_torus_closest import (
    PIECEWISE_TORUS_ARC_ARCHIVE, PIECEWISE_TORUS_ARC_CLOSEST, PIECEWISE_TORUS_ARCHIVE, PIECEWISE_TORUS_CLOSEST,
)
from UI.model.material_body_identity import MATERIAL_IDENTITY_ARCHIVE, material_identity_archive_used


from UI.model.tracked_physical_open_sections import TRACKED_PHYSICAL_OPEN_SECTION, TRACKED_PHYSICAL_OPEN_ARCHIVE
from UI.model.tracked_physical_seam_sections import TRACKED_PHYSICAL_SEAM_SECTION, TRACKED_PHYSICAL_SEAM_ARCHIVE
from UI.model.tracked_closed_revolution_section import TRACKED_CLOSED_REVOLUTION_SECTION, TRACKED_CLOSED_REVOLUTION_ARCHIVE
from UI.model.tracked_convex_interior_section import (TRACKED_CONVEX_INTERIOR_SECTION, CONVEX_INTERIOR_ARCHIVE,
    TRACKED_CONVEX_GRAPH_SECTION, CONVEX_GRAPH_ARCHIVE)
from UI.model.tracked_partitioned_interior_section import TRACKED_PARTITIONED_INTERIOR_SECTION, PARTITIONED_INTERIOR_ARCHIVE
from UI.model.exact_revolution_plane_section import EXACT_REVOLUTION_PLANE_SECTION, EXACT_REVOLUTION_PLANE_ARCHIVE
from UI.model.sketch_generic_trimmed_closest import (
    GENERIC_APPROXIMATE_CURVE_CLOSEST,GENERIC_APPROXIMATE_CURVE_ARCHIVE,
    GENERIC_NUMERICAL_POINT_MODES,GENERIC_NUMERICAL_POINT_ARCHIVE,
    GENERIC_INDEPENDENT_TRIM_WITNESS,GENERIC_INDEPENDENT_TRIM_ARCHIVE,
    GENERIC_APPROXIMATE_PERIODIC_CHART,GENERIC_APPROXIMATE_PERIODIC_ARCHIVE,
    GENERIC_APPROXIMATE_CLOSED_SOURCE,GENERIC_APPROXIMATE_CLOSED_ARCHIVE,
)

from UI.model.sketch_generic_closest_runs import GENERIC_APPROXIMATE_TRIM_RUNS,GENERIC_APPROXIMATE_TRIM_RUNS_ARCHIVE

_PROJECTION_ARCHIVE_MODES = (
    (94, ('closest',)),
    (95, ('intersection',)),
    (107, ('closest_sphere',)),
    (108, ('intersection_cylinder',)),
    (109, PARALLEL_CURVE_MODES),
    (135, ('intersection_sphere',)),
    (143, ('closest_circle_cylinder', 'closest_circle_sphere')),
    (170, ('intersection_cone',)),
    (174, ('closest_circle_cone',)),
    (175, ('closest_cone',)),
    (186, ('closest_trim_cylinder',)),
    (192, ('closest_sector_arc_cylinder',)),
    (251, ADVANCED_SURFACE_SKETCH_MODES),
    (261, SECTION_GROUP_MODES),
    (ROUND_PATCH_PROJECTION_VERSION, NEW_ROUND_PATCH_ARCHIVE_MODES),
    (ELLIPTICAL_CLOSEST_ARCHIVE, (ELLIPTICAL_CYLINDER_CLOSEST, ECCENTRIC_CIRCLE_CYLINDER_CLOSEST)),
    (CONIC_CYLINDER_COVERAGE_ARCHIVE, FULL_CONIC_CYLINDER_COVERAGE_MODES),
    (TILTED_ELLIPSE_CYLINDER_ARCHIVE, (TILTED_ELLIPSE_CYLINDER_CLOSEST,)),
    (TILTED_ELLIPSE_CYLINDER_SECTOR_ARCHIVE, (TILTED_ELLIPSE_CYLINDER_SECTOR_CLOSEST,)),
    (TILTED_ELLIPSE_SECTOR_SIDE_ARCHIVE, (TILTED_ELLIPSE_SECTOR_SIDE_CLOSEST,)),
    (TILTED_ELLIPSE_SECTOR_BOTH_SIDES_ARCHIVE, (TILTED_ELLIPSE_SECTOR_BOTH_SIDES_CLOSEST,)),
    (TILTED_ELLIPSE_CYLINDER_RIMS_ARCHIVE, (TILTED_ELLIPSE_CYLINDER_RIMS_CLOSEST,)),
    (TILTED_CLOSED_ELLIPSE_CYLINDER_RIMS_ARCHIVE, (TILTED_CLOSED_ELLIPSE_CYLINDER_RIMS_CLOSEST,)),
    (TILTED_ELLIPSE_SECTOR_AXIAL_RIMS_ARCHIVE, (TILTED_ELLIPSE_SECTOR_AXIAL_RIMS_CLOSEST,)),
    (TILTED_ELLIPSE_SECTOR_CORNERS_ARCHIVE, (TILTED_ELLIPSE_SECTOR_CORNERS_CLOSEST,)),
    (TILTED_ELLIPSE_CONE_ARCHIVE, (TILTED_ELLIPSE_CONE_CLOSEST,)),
    (TILTED_CLOSED_ELLIPSE_CONE_ARCHIVE, (TILTED_CLOSED_ELLIPSE_CONE_CLOSEST,)),
    (TILTED_ELLIPSE_CONE_RIM_ARCHIVE, TILTED_ELLIPSE_CONE_RIM_MODES),
    (TILTED_ELLIPSE_CONE_MIXED_ARCHIVE, (TILTED_ELLIPSE_CONE_MIXED, TILTED_CLOSED_ELLIPSE_CONE_MIXED)),
    (TILTED_ELLIPSE_CONE_SECTOR_ARCHIVE, TILTED_ELLIPSE_CONE_SECTOR_MODES),
    (TILTED_ELLIPSE_CONE_SECTOR_SIDES_ARCHIVE, (TILTED_ELLIPSE_CONE_SECTOR_SIDES,)),
    (TILTED_ELLIPSE_CONE_SECTOR_CORNERS_ARCHIVE, (TILTED_ELLIPSE_CONE_SECTOR_CORNERS,)),
    (TILTED_ELLIPSE_CONE_SINGLE_SIDE_ARCHIVE, TILTED_ELLIPSE_CONE_SINGLE_SIDE_MODES),
    (TILTED_ELLIPSE_CONE_SINGLE_SIDE_CORNERS_ARCHIVE, TILTED_ELLIPSE_CONE_SINGLE_SIDE_CORNER_MODES),
    (TILTED_ELLIPSE_CONE_SECTOR_CLIPPED_ARCHIVE, (TILTED_ELLIPSE_CONE_SECTOR_CLIPPED,)),
    (TILTED_CONE_CORNER_POINT_ARCHIVE, TILTED_CONE_CORNER_POINT_MODES),
    (TILTED_ELLIPSE_SINGLE_RIM_ARCHIVE, TILTED_ELLIPSE_SINGLE_RIM_MODES),
    (CONIC_SECTOR_COVERAGE_ARCHIVE, CONIC_SECTOR_COVERAGE_MODES),
    (FREEFORM_SECTION_ARCHIVE, FREEFORM_SECTION_MODES),
    (GENERATED_SECTION_ARCHIVE, GENERATED_SECTION_MODES),
    (PLANAR_RECTANGLE_CLOSEST_ARCHIVE, (PLANAR_RECTANGLE_CLOSEST,)),
    (PLANAR_DISK_CLOSEST_ARCHIVE, (PLANAR_DISK_CLOSEST,)),
    (PLANAR_ELLIPTIC_DISK_ARCHIVE, (PLANAR_ELLIPTIC_DISK_CLOSEST,)),
    (PLANAR_ELLIPTIC_OPENINGS_ARCHIVE, (PLANAR_ELLIPTIC_OPENINGS_CLOSEST,)),
    (PLANAR_ELLIPTIC_CONIC_OPENINGS_ARCHIVE, (PLANAR_ELLIPTIC_CONIC_OPENINGS_CLOSEST,)),
    (PLANAR_CONVEX_CLOSEST_ARCHIVE, (PLANAR_CONVEX_CLOSEST,)),
    (PLANAR_CONIC_CONVEX_ARCHIVE,(PLANAR_CONIC_CONVEX_CLOSEST,)),
    (PLANAR_CONIC_REGION_ARCHIVE,(PLANAR_CONIC_REGION_CLOSEST,)),
    (PLANAR_CONIC_PIERCED_ARCHIVE,(PLANAR_CONIC_PIERCED_CLOSEST,)),
    (PLANAR_SPLINE_ELLIPTIC_TWO_ENDPOINT_RIMS_ARCHIVE, (PLANAR_SPLINE_ELLIPTIC_TWO_ENDPOINT_RIMS_CLOSEST,)),
    (PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_ARCHIVE, (PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_CLOSEST,)),
    (PLANAR_SPLINE_ELLIPTIC_ENDPOINT_RIM_ARCHIVE, (PLANAR_SPLINE_ELLIPTIC_ENDPOINT_RIM_CLOSEST,)),
    (PLANAR_SPLINE_ELLIPTIC_INSIDE_RIM_ARCHIVE, (PLANAR_SPLINE_ELLIPTIC_INSIDE_RIM_CLOSEST,)),
    (PLANAR_SPLINE_ELLIPTIC_MULTI_RIM_ARCHIVE, (PLANAR_SPLINE_ELLIPTIC_MULTI_RIM_CLOSEST,)),
    (PLANAR_SPLINE_ELLIPTIC_KNOT_RIM_ARCHIVE, (PLANAR_SPLINE_ELLIPTIC_KNOT_RIM_CLOSEST,)),
    (PLANAR_SPLINE_ELLIPTIC_RIM_ARCHIVE, (PLANAR_SPLINE_ELLIPTIC_RIM_CLOSEST,)),
    (PLANAR_SPLINE_ELLIPTIC_ARCHIVE, (PLANAR_SPLINE_ELLIPTIC_CLOSEST,)),
    (PLANAR_SPLINE_CONVEX_ARCHIVE,(PLANAR_SPLINE_CONVEX_CLOSEST,)),
    (PLANAR_SPLINE_REGION_ARCHIVE,(PLANAR_SPLINE_REGION_CLOSEST,)),
    (PLANAR_SPLINE_PIERCED_ARCHIVE,(PLANAR_SPLINE_PIERCED_CLOSEST,)),
    (PLANAR_SEGMENT_PIERCED_ARCHIVE,(PLANAR_SEGMENT_PIERCED_CLOSEST,)),
    (ECCENTRIC_PLANAR_ARCHIVE, ECCENTRIC_PLANAR_MODES),
    (PLANAR_CONIC_ROUND_ARCHIVE,PLANAR_CONIC_ROUND_MODES),
    (PLANAR_SPLINE_ROUND_ARCHIVE,PLANAR_SPLINE_ROUND_MODES),
    (SPLINE_CYLINDER_ARCHIVE,(SPLINE_CYLINDER_CLOSEST,)),
    (SPLINE_CYLINDER_RIM_ARCHIVE,SPLINE_CYLINDER_FULL_RIM_MODES),
    (SPLINE_CYLINDER_SECTOR_RIM_ARCHIVE,SPLINE_CYLINDER_SECTOR_RIM_MODES),
    (SPLINE_CYLINDER_SIDE_CLAMP_ARCHIVE,SPLINE_CYLINDER_SIDE_CLAMP_MODES),
    (SPLINE_CYLINDER_BOTH_SIDES_ARCHIVE,SPLINE_CYLINDER_BOTH_SIDES_MODES),
    (SPLINE_CYLINDER_GENERATOR_ARCHIVE, SPLINE_CYLINDER_GENERATOR_MODES),
    (CYLINDER_SPATIAL_SPLINE_ARCHIVE, (CYLINDER_SPATIAL_SPLINE_CLOSEST,)),
    (CYLINDER_WEIGHTED_SPATIAL_SPLINE_ARCHIVE, (CYLINDER_WEIGHTED_SPATIAL_SPLINE,)),
    (CYLINDER_WEIGHTED_SPATIAL_CLAMP_ARCHIVE, (CYLINDER_WEIGHTED_SPATIAL_CLAMP,)),
    (CYLINDER_WEIGHTED_SPATIAL_TWO_SIDES_ARCHIVE, (CYLINDER_WEIGHTED_SPATIAL_TWO_SIDES,)),
    (CYLINDER_WEIGHTED_SPATIAL_SIDE_RIM_ARCHIVE, (CYLINDER_WEIGHTED_SPATIAL_SIDE_RIM,)),
    (CYLINDER_WEIGHTED_SPATIAL_CORNER_ARCHIVE, (CYLINDER_WEIGHTED_SPATIAL_CORNER,)),
    (CYLINDER_WEIGHTED_EXTENDED_CORNER_ARCHIVE, CYLINDER_WEIGHTED_EXTENDED_CORNER_MODES),
    (CYLINDRICAL_OPENING_CLOSEST_ARCHIVE, CYLINDRICAL_OPENING_CLOSEST_MODES),
    (CYLINDRICAL_POINT_ARCHIVE, CYLINDRICAL_POINT_MODES),
    (CONICAL_OPENING_CLOSEST_ARCHIVE, CONICAL_OPENING_CLOSEST_MODES),
    (CONICAL_POINT_ARCHIVE, CONICAL_POINT_MODES),
    (SPHERICAL_POINT_ARCHIVE, SPHERICAL_POINT_MODES),
    (SPHERICAL_SECTOR_POINT_ARCHIVE, SPHERICAL_SECTOR_POINT_MODES),
    (SPHERICAL_PATCH_POINT_ARCHIVE, SPHERICAL_PATCH_POINT_MODES),
    (SPHERICAL_POLAR_PATCH_POINT_ARCHIVE, SPHERICAL_POLAR_PATCH_POINT_MODES),
    (TOROIDAL_POINT_ARCHIVE, TOROIDAL_POINT_MODES),
    (BEZIER_POINT_ARCHIVE, BEZIER_POINT_MODES),
    (RECTANGULAR_BEZIER_POINT_ARCHIVE, RECTANGULAR_BEZIER_POINT_MODES),
    (GENERIC_TRIM_SECTION_ARCHIVE, (TRACKED_GENERIC_TRIM,)),
    (TRACKED_PHYSICAL_OPEN_ARCHIVE, (TRACKED_PHYSICAL_OPEN_SECTION,)),
    (TRACKED_PHYSICAL_SEAM_ARCHIVE, (TRACKED_PHYSICAL_SEAM_SECTION,)),
    (TRACKED_CLOSED_REVOLUTION_ARCHIVE, (TRACKED_CLOSED_REVOLUTION_SECTION,)),
    (CONVEX_INTERIOR_ARCHIVE, (TRACKED_CONVEX_INTERIOR_SECTION,)),
    (CONVEX_GRAPH_ARCHIVE, (TRACKED_CONVEX_GRAPH_SECTION,)),
    (PARTITIONED_INTERIOR_ARCHIVE, (TRACKED_PARTITIONED_INTERIOR_SECTION,)),
    (EXACT_REVOLUTION_PLANE_ARCHIVE, (EXACT_REVOLUTION_PLANE_SECTION,)),
    (GENERIC_APPROXIMATE_CURVE_ARCHIVE, (GENERIC_APPROXIMATE_CURVE_CLOSEST,)),
    (GENERIC_NUMERICAL_POINT_ARCHIVE, GENERIC_NUMERICAL_POINT_MODES),
    (CYLINDER_ARC_CLAMP_ARCHIVE, (CYLINDER_ARC_CLAMP_MODE,)),
    (TRACKED_GENERIC_CYLINDER_RAILS_ARCHIVE, (TRACKED_GENERIC_CYLINDER_RAILS,)),
    (TRACKED_GENERIC_SPHERICAL_ARCS_ARCHIVE, (TRACKED_GENERIC_SPHERICAL_ARCS,)),
    (SPHERICAL_SEAM_NORMALIZED_ARCHIVE, (SPHERICAL_SEAM_NORMALIZED_ARCS,)),
    (CYLINDER_WEIGHTED_SPATIAL_SIDE_ARCHIVE, (CYLINDER_WEIGHTED_SPATIAL_SIDE,)),
    (CYLINDER_WEIGHTED_SPATIAL_TWO_RIMS_ARCHIVE, (CYLINDER_WEIGHTED_SPATIAL_TWO_RIMS,)),
    (CYLINDER_SPATIAL_SPLINE_CLAMP_ARCHIVE, (CYLINDER_SPATIAL_SPLINE_CLAMP,)),
    (CYLINDER_SPATIAL_SPLINE_TWO_RIMS_ARCHIVE, (CYLINDER_SPATIAL_SPLINE_TWO_RIMS,)),
    (CYLINDER_SPATIAL_SPLINE_SIDE_ARCHIVE, (CYLINDER_SPATIAL_SPLINE_SIDE,)),
    (CYLINDER_SPATIAL_SPLINE_TWO_SIDES_ARCHIVE, (CYLINDER_SPATIAL_SPLINE_TWO_SIDES,)),
    (CYLINDER_SPATIAL_SPLINE_SIDE_RIM_ARCHIVE, (CYLINDER_SPATIAL_SPLINE_SIDE_RIM,)),
    (CYLINDER_SPATIAL_SPLINE_CORNER_ARCHIVE, (CYLINDER_SPATIAL_SPLINE_CORNER,)),
    (CYLINDER_SPATIAL_SPLINE_TWO_CORNERS_ARCHIVE, (CYLINDER_SPATIAL_SPLINE_TWO_CORNERS,)),
    (CYLINDER_SPATIAL_SPLINE_CORNER_TWO_SIDES_ARCHIVE, (CYLINDER_SPATIAL_SPLINE_CORNER_TWO_SIDES,)),
    (CYLINDER_SPATIAL_SPLINE_CORNER_TWO_RIMS_ARCHIVE, (CYLINDER_SPATIAL_SPLINE_CORNER_TWO_RIMS,)),
    (SPLINE_CYLINDER_COVERAGE_ARCHIVE,(SPLINE_CYLINDER_COVERAGE,)),
    (SPLINE_SECTOR_COVERAGE_ARCHIVE,(SPLINE_SECTOR_COVERAGE,)),
    (MERIDIAN_SPLINE_ARCHIVE, MERIDIAN_SPLINE_MODES),
    (SECTOR_SPLINE_ARCHIVE, SECTOR_SPLINE_MODES),
    (EQUATORIAL_SECTOR_ARCHIVE, EQUATORIAL_SECTOR_MODES),
    (TORUS_MERIDIAN_CLAMP_ARCHIVE, (TORUS_MERIDIAN_CLAMP,)),
    (SPHERE_MERIDIAN_CLAMP_ARCHIVE, (SPHERE_MERIDIAN_CLAMP,)),
    (PLANAR_POINT_CLOSEST_ARCHIVE, (PLANAR_POINT_CLOSEST,)),
    (PLANAR_DATUM_POINT_CLOSEST_ARCHIVE, (PLANAR_DATUM_POINT_CLOSEST,)),
    (PLANAR_VERTEX_CLOSEST_ARCHIVE, (PLANAR_VERTEX_CLOSEST,)),
    (ROUND_VERTEX_CLOSEST_ARCHIVE, (ROUND_VERTEX_CLOSEST,)),
    (BEZIER_VERTEX_CLOSEST_ARCHIVE, (BEZIER_VERTEX_CLOSEST,)),
    (RATIONAL_BEZIER_VERTEX_CLOSEST_ARCHIVE, (RATIONAL_BEZIER_VERTEX_CLOSEST,)),
    (RATIONAL_BSPLINE_VERTEX_CLOSEST_ARCHIVE, (RATIONAL_BSPLINE_VERTEX_CLOSEST,)),
    (OPENED_RATIONAL_BSPLINE_VERTEX_CLOSEST_ARCHIVE, (OPENED_RATIONAL_BSPLINE_VERTEX_CLOSEST,)),
    (OPENED_RECTANGULAR_RATIONAL_BSPLINE_VERTEX_CLOSEST_ARCHIVE, (OPENED_RECTANGULAR_RATIONAL_BSPLINE_VERTEX_CLOSEST,)),
    (MULTI_OPENED_RECTANGULAR_BSPLINE_VERTEX_CLOSEST_ARCHIVE, (MULTI_OPENED_RECTANGULAR_BSPLINE_VERTEX_CLOSEST,)),
    (CHAMFERED_RATIONAL_BSPLINE_VERTEX_ARCHIVE, (CHAMFERED_RATIONAL_BSPLINE_VERTEX_CLOSEST,)),
    (PLANAR_POINT_VECTOR_ARCHIVE, (PLANAR_POINT_VECTOR,)),
    (PLANAR_POINT_AXIS_VECTOR_ARCHIVE, (PLANAR_POINT_AXIS_VECTOR,)),
    (PLANAR_POINT_GEOMETRY_VECTOR_ARCHIVE, (PLANAR_POINT_GEOMETRY_VECTOR,)),
    (PLANAR_VERTEX_GEOMETRY_VECTOR_ARCHIVE, (PLANAR_VERTEX_GEOMETRY_VECTOR,)),
    (PARALLEL_SPLINE_ARCHIVE, PARALLEL_SPLINE_MODES),
    (PLANAR_POLYGON_CLOSEST_ARCHIVE, (PLANAR_POLYGON_CLOSEST,)),
    (PLANAR_ANNULUS_CLOSEST_ARCHIVE, (PLANAR_ANNULUS_CLOSEST,)),
    (CONE_VECTOR_LINK_VERSION,VECTOR_CONE_MODES),
    (GENERATED_AXIAL_SKETCH_ARCHIVE,GENERATED_AXIAL_SKETCH_MODES),
    (SPLINE_ISO_VECTOR_ARCHIVE,(SPLINE_ISO_VECTOR_MODE,)),
    (RATIONAL_SPLINE_VECTOR_ARCHIVE, (RATIONAL_SPLINE_VECTOR_MODE,)),
    (WEIGHTED_CHART_VECTOR_ARCHIVE, (WEIGHTED_CHART_VECTOR_MODE,)),
    (CONIC_SPLINE_VECTOR_ARCHIVE, CONIC_SPLINE_VECTOR_MODES),
    (HOLED_SPLINE_VECTOR_ARCHIVE, HOLED_SPLINE_VECTOR_MODES),
    (EXACT_SPLINE_CURTAIN_ARCHIVE, EXACT_SPLINE_CURTAIN_MODES),
    (EXACT_OPENED_CURTAIN_ARCHIVE, EXACT_OPENED_CURTAIN_MODES),
    (EXACT_SPLINE_FACE_PAIR_ARCHIVE, EXACT_SPLINE_CONVEX_PAIR_MODES),
    (EXACT_SPLINE_REGION_PAIR_ARCHIVE, EXACT_SPLINE_REGION_PAIR_MODES),
    (EXACT_AFFINE_SKETCH_SECTION_ARCHIVE, (EXACT_AFFINE_SKETCH_SECTION,)),
    (EXACT_COMPOSED_SKETCH_SECTION_ARCHIVE, (EXACT_COMPOSED_SKETCH_SECTION,)),
    (EXACT_REDUCED_SKETCH_SECTION_ARCHIVE, (EXACT_REDUCED_SKETCH_SECTION,)),
    (EXACT_CLOSED_CONIC_SKETCH_ARCHIVE, (EXACT_CLOSED_CONIC_SKETCH_SECTION,)),
    (EXACT_CLOSED_CONIC_RAIL_ARCHIVE, (EXACT_CLOSED_CONIC_RAIL_SECTION,)),
    (EXACT_OPEN_CONIC_RAIL_ARCHIVE, (EXACT_OPEN_CONIC_RAIL_SECTION,)),
    (EXACT_OPEN_CONIC_ARC_ARCHIVE, (EXACT_OPEN_CONIC_ARC_SECTION,)),
    (EXACT_MATCHED_CONIC_SKETCH_ARCHIVE, (EXACT_MATCHED_CONIC_SKETCH_SECTION,)),
    (EXACT_MATCHED_CLOSED_CONIC_SKETCH_ARCHIVE, (EXACT_MATCHED_CLOSED_CONIC_SKETCH_SECTION,)),
    (EXACT_MATCHED_MIXED_CONIC_SKETCH_ARCHIVE, (EXACT_MATCHED_MIXED_CONIC_SKETCH_SECTION,)),
    (TRACKED_TWO_SKETCH_SECTION_ARCHIVE, (TRACKED_TWO_SKETCH_SECTION,)),
    (EXACT_ALIGNED_PROJECTIVE_SKETCH_ARCHIVE, (EXACT_ALIGNED_PROJECTIVE_SKETCH_SECTION,)),
    (EXACT_PIECEWISE_PROJECTIVE_SKETCH_ARCHIVE, (EXACT_PIECEWISE_PROJECTIVE_SKETCH_SECTION,)),
    (EXACT_PROJECTIVE_REVERSING_SKETCH_ARCHIVE, (EXACT_PROJECTIVE_REVERSING_SKETCH_SECTION,)),
    (EXACT_REVERSING_SKETCH_ARCHIVE, (EXACT_REVERSING_SKETCH_SECTION,)),
    (EXACT_MULTI_PROJECTIVE_SKETCH_ARCHIVE, (EXACT_MULTI_PROJECTIVE_SKETCH_SECTION,)),
    (EXACT_MULTI_REVERSING_SKETCH_ARCHIVE, (EXACT_MULTI_REVERSING_SKETCH_SECTION,)),
    (EXACT_PAIRED_REVERSING_SKETCH_ARCHIVE, (EXACT_PAIRED_REVERSING_SKETCH_SECTION,)),
    (EXACT_ALIGNED_REVERSING_SKETCH_ARCHIVE, (EXACT_ALIGNED_REVERSING_SKETCH_SECTION,)),
    (EXACT_SPLINE_LINE_SKETCH_ARCHIVE, (EXACT_SPLINE_LINE_SKETCH_SECTION,)),
    (EXACT_SPLINE_LINE_RAIL_ARCHIVE, (EXACT_SPLINE_LINE_RAIL_SECTION,)),
    (EXACT_PERIODIC_SPLINE_LINE_ARCHIVE, (EXACT_PERIODIC_SPLINE_LINE_SECTION,)),
    (EXACT_PERIODIC_SPLINE_RAIL_ARCHIVE, (EXACT_PERIODIC_SPLINE_RAIL_SECTION,)),
    (EXACT_EXTRUDED_FACE_SECTION_ARCHIVE, (EXACT_EXTRUDED_FACE_SECTION,)),
    (EXACT_COMPOSED_EXTRUDED_SECTION_ARCHIVE, (EXACT_COMPOSED_EXTRUDED_SECTION,)),
    (EXACT_NATIVE_CHART_EXTRUDED_ARCHIVE, (EXACT_NATIVE_CHART_EXTRUDED_SECTION,)),
    (EXACT_REDUCED_EXTRUDED_SECTION_ARCHIVE, (EXACT_REDUCED_EXTRUDED_SECTION,)),
    (EXACT_ROUND_SLOT_EXTRUDED_ARCHIVE, (EXACT_ROUND_SLOT_EXTRUDED_SECTION,)),
    (EXACT_SPLINE_SPLINE_SECTION_ARCHIVE, (EXACT_SPLINE_SPLINE_SECTION,)),
    (EXACT_SPLINE_SPLINE_V_ARCHIVE, (EXACT_SPLINE_SPLINE_V_SECTION,)),
    (EXACT_SPLINE_SPLINE_SEAM_ARCHIVE, SPLINE_SPLINE_SEAM_MODES),
    (EXACT_SPLINE_SPLINE_MIXED_ARCHIVE, (EXACT_SPLINE_SPLINE_MIXED,)),
    (EXACT_WEIGHTED_SPLINE_SPLINE_ARCHIVE, WEIGHTED_SPLINE_SPLINE_MODES),
    (EXACT_DISTINCT_WEIGHT_SPLINE_ARCHIVE, DISTINCT_WEIGHT_SPLINE_MODES),
    (MIXED_WEIGHT_SPLINE_ARCHIVE, MIXED_WEIGHT_SPLINE_MODES),
    (WEIGHTED_SPLINE_AXIS_SWITCH_ARCHIVE, (WEIGHTED_SPLINE_AXIS_SWITCH,)),
    (WEIGHTED_SPLINE_SEAM_ARCHIVE, WEIGHTED_SPLINE_SEAM_MODES),
    (PIECEWISE_CYLINDER_ARCHIVE, (PIECEWISE_CYLINDER_CLOSEST,)),
    (CYLINDER_RAIL_ARCHIVE, (CYLINDER_RAIL_SECTION,)),
    (COAXIAL_ROUND_ARCHIVE, (COAXIAL_ROUND_SECTION,)),
    (TOROIDAL_ROUND_ARCHIVE, (TOROIDAL_ROUND_SECTION,)),
    (CROSS_CYLINDER_ARCHIVE, (CROSS_CYLINDER_SECTION,)),
    (OBLIQUE_CROSS_CYLINDER_ARCHIVE, (OBLIQUE_CROSS_CYLINDER_SECTION,)),
    (OPEN_CONE_ARCHIVE, (OPEN_CONE_SECTION,)),
    (INCLINED_TORUS_ARCHIVE, (INCLINED_TORUS_SECTION,)),
    (INCLINED_TORUS_CROSSING_ARCHIVE, (INCLINED_TORUS_CROSSING,)),
    (INCLINED_TORUS_ONE_CONTACT_ARCHIVE, (INCLINED_TORUS_ONE_CONTACT,)),
    (INCLINED_TORUS_TWO_OPEN_CONTACTS_ARCHIVE, (INCLINED_TORUS_TWO_OPEN_CONTACTS,)),
    (INCLINED_TORUS_MIXED_CONTACTS_ARCHIVE, (INCLINED_TORUS_MIXED_CONTACTS,)),
    (SPHERE_PLANE_ARCHIVE, (SPHERE_PLANE_SECTION,)),
    (SPHERE_PLANE_ARCS_ARCHIVE, (SPHERE_PLANE_ARCS_SECTION,)),
    (SPHERE_SECTOR_ARCS_ARCHIVE, (SPHERE_SECTOR_ARCS_SECTION,)),
    (SPHERE_BAND_ARCS_ARCHIVE, (SPHERE_BAND_ARCS_SECTION,)),
    (SPHERE_PAIR_SECTION_ARCHIVE, (SPHERE_PAIR_SECTION,)),
    (SPHERICAL_PATCH_PAIR_SECTION_ARCHIVE, (SPHERICAL_PATCH_PAIR_SECTION,)),
    (RATIONAL_BEZIER_POINT_ARCHIVE, RATIONAL_BEZIER_POINT_MODES),
    (RATIONAL_BSPLINE_POINT_ARCHIVE, RATIONAL_BSPLINE_POINT_MODES),
    (CHAMFERED_RATIONAL_BSPLINE_POINT_ARCHIVE, CHAMFERED_RATIONAL_BSPLINE_POINT_MODES),
    (CHAMFERED_BSPLINE_RAY_ARCHIVE, CHAMFERED_BSPLINE_RAY_VECTOR_MODES),
    (CHAMFERED_BSPLINE_RAY_AXIS_ARCHIVE, CHAMFERED_BSPLINE_RAY_AXIS_MODES),
    (OPENED_CHAMFERED_BSPLINE_POINT_ARCHIVE, (*OPENED_CHAMFERED_BSPLINE_POINT_MODES,OPENED_CHAMFERED_BSPLINE_VERTEX_CLOSEST)),
    (OPENED_CHAMFERED_BSPLINE_RAY_ARCHIVE, OPENED_CHAMFERED_BSPLINE_RAY_VECTOR_MODES),
    (OPENED_CHAMFERED_BSPLINE_RAY_AXIS_ARCHIVE, OPENED_CHAMFERED_BSPLINE_RAY_AXIS_MODES),
    (OPENED_RATIONAL_BSPLINE_POINT_ARCHIVE, OPENED_RATIONAL_BSPLINE_POINT_MODES),
    (DOUBLE_OPENED_RATIONAL_BSPLINE_POINT_ARCHIVE, DOUBLE_OPENED_RATIONAL_BSPLINE_POINT_MODES),
    (MULTI_OPENED_RATIONAL_BSPLINE_POINT_ARCHIVE, MULTI_OPENED_RATIONAL_BSPLINE_POINT_MODES),
    (OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_ARCHIVE, OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_MODES),
    (MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_ARCHIVE, MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_MODES),
    (RATIONAL_BSPLINE_RAY_ARCHIVE, RATIONAL_BSPLINE_RAY_VECTOR_MODES),
    (RATIONAL_BSPLINE_RAY_AXIS_ARCHIVE, RATIONAL_BSPLINE_RAY_AXIS_MODES),
    (MULTI_RECTANGULAR_BSPLINE_RAY_ARCHIVE, MULTI_RECTANGULAR_BSPLINE_RAY_VECTOR_MODES),
    (MULTI_RECTANGULAR_BSPLINE_RAY_AXIS_ARCHIVE, MULTI_RECTANGULAR_BSPLINE_RAY_AXIS_MODES),
    (RATIONAL_BEZIER_RAY_ARCHIVE, RATIONAL_BEZIER_RAY_MODES),
    (SPHERICAL_RAY_ARCHIVE, SPHERICAL_RAY_MODES),
    (CYLINDRICAL_RAY_ARCHIVE, CYLINDRICAL_RAY_MODES),
    (CYLINDRICAL_OPENING_RAY_ARCHIVE, CYLINDRICAL_OPENING_RAY_MODES),
    (CONICAL_RAY_ARCHIVE, CONICAL_RAY_MODES),
    (CONICAL_TWO_OPENING_ARCHIVE, (*CONICAL_TWO_OPENING_RAY_MODES, *CONICAL_TWO_OPENING_CLOSEST_MODES)),
    (CONICAL_OPENING_RAY_ARCHIVE, CONICAL_OPENING_RAY_MODES),
    (TOROIDAL_RAY_ARCHIVE, TOROIDAL_RAY_MODES),
    (RECTANGULAR_RATIONAL_BSPLINE_POINT_ARCHIVE, RECTANGULAR_RATIONAL_BSPLINE_POINT_MODES),
    (RECTANGULAR_RATIONAL_BEZIER_POINT_ARCHIVE, RECTANGULAR_RATIONAL_BEZIER_POINT_MODES),
    (CYLINDER_PLANE_ARCHIVE, (CYLINDER_PLANE_SECTION,)),
    (CYLINDER_OPENING_PLANE_ARCHIVE, (CYLINDER_OPENING_PLANE_SECTION,)),
    (PLATE_CLIPPED_SECTOR_ARCHIVE, (PLATE_CLIPPED_SECTOR_SECTION,)),
    (TWO_WINDOW_SECTOR_ARCHIVE, (TWO_WINDOW_SECTOR_SECTION,)),
    (TWO_WINDOW_PLATE_ARCHIVE, (TWO_WINDOW_PLATE_SECTION,)),
    (CONE_WINDOW_ARCHIVE, (CONE_WINDOW_SECTION,)),
    (CONE_TWO_WINDOW_ARCHIVE, (CONE_TWO_WINDOW_SECTION,)),
    (CONE_CLIPPED_WINDOW_ARCHIVE, (CONE_CLIPPED_WINDOW_SECTION,)),
    (CONE_CLIPPED_TWO_WINDOW_ARCHIVE, (CONE_CLIPPED_TWO_WINDOW_SECTION,)),
    (CYLINDER_SECTOR_OPENING_PLANE_ARCHIVE, (CYLINDER_SECTOR_OPENING_PLANE_SECTION,)),
    (CONE_PLANE_ELLIPSE_ARCHIVE, (CONE_PLANE_ELLIPSE_SECTION,)),
    (TORUS_MERIDIAN_ARCHIVE, (TORUS_MERIDIAN_SECTION,)),
    (TORUS_AXIAL_ARCHIVE, (TORUS_AXIAL_SECTION,)),
    (TORUS_AXIAL_ARCS_ARCHIVE, (TORUS_AXIAL_ARCS_SECTION,)),
    (TORUS_MERIDIAN_ARCS_ARCHIVE, (TORUS_MERIDIAN_ARCS_SECTION,)),
    (CONIC_RAIL_ARCHIVE, (CONIC_RAIL_SECTION,)),
    (CENTRAL_CONIC_SPHERE_ARCHIVE, (CENTRAL_CONIC_SPHERE_CLOSEST,)),
    (CENTRAL_SPLINE_SPHERE_ARCHIVE, (CENTRAL_SPLINE_SPHERE_CLOSEST,)),
    (CENTRAL_SPLINE_SPHERE_TRIM_ARCHIVE, (CENTRAL_SPLINE_SPHERE_TRIM_CLOSEST,)),
    (CENTRAL_SPLINE_SPHERE_RIM_ARCHIVE, CENTRAL_SPLINE_SPHERE_FULL_RIM_MODES),
    (CENTRAL_SPLINE_SPHERE_SECTOR_RIM_ARCHIVE, CENTRAL_SPLINE_SPHERE_SECTOR_RIM_MODES),
    (CENTRAL_SPLINE_SPHERE_MIXED_ARCHIVE, (CENTRAL_SPLINE_SPHERE_MIXED,)),
    (CENTRAL_SPLINE_SPHERE_SECTOR_MIXED_ARCHIVE, (CENTRAL_SPLINE_SPHERE_SECTOR_MIXED,)),
    (CONIC_SPHERE_SECTOR_ARCHIVE, (CONIC_SPHERE_SECTOR_CLOSEST,)),
    (CONIC_SPHERE_BAND_ARCHIVE, (CONIC_SPHERE_BAND_CLOSEST,)),
    (SPHERE_CONIC_RIM_COVERAGE_ARCHIVE, SPHERE_FULL_RIM_COVERAGE_MODES),
    (SPHERE_SECTOR_RIM_COVERAGE_ARCHIVE, SPHERE_SECTOR_RIM_COVERAGE_MODES),
    (CONE_CONIC_RIM_ARCHIVE, CONE_FULL_RIM_MODES),
    (CONE_SECTOR_RIM_ARCHIVE, CONE_SECTOR_RIM_MODES),
    (TORUS_CONIC_RIM_ARCHIVE, TORUS_FULL_RIM_MODES),
    (TORUS_SECTOR_RIM_ARCHIVE, TORUS_SECTOR_RIM_MODES),
    (PIECEWISE_CONE_ARCHIVE, (PIECEWISE_CONE_CLOSEST,)),
    (PIECEWISE_SPHERE_ARCHIVE, (PIECEWISE_SPHERE_CLOSEST,)),
    (PIECEWISE_TORUS_ARCHIVE, (PIECEWISE_TORUS_CLOSEST,)),
    (PIECEWISE_TORUS_ARC_ARCHIVE, (PIECEWISE_TORUS_ARC_CLOSEST,)),
)
from UI.model.spline_section_boundary_identity import SPLINE_SECTION_BOUNDARY_ARCHIVE, SPLINE_SECTION_BOUNDARY_IDENTITY
from UI.model.spline_section_endpoint_owners import SPLINE_SECTION_ENDPOINT_ARCHIVE, SPLINE_SECTION_ENDPOINT_OWNERS
from UI.model.spline_section_outer_chamfer import (
    SPLINE_SECTION_CHAMFER_OPENINGS_ARCHIVE, SPLINE_SECTION_OUTER_CHAMFER_ARCHIVE, SPLINE_SECTION_OUTER_CHAMFER,
)
from UI.model.sketch_projection_direction import PROJECTION_DIRECTION_ARCHIVE, PROJECTION_DIRECTION_REFERENCE
from UI.model.sketch_point_ray_guide import POINT_RAY_GEOMETRY_GUIDE_ARCHIVE
from UI.model.sketch_rational_ray_recipes import RATIONAL_SURFACE_RAY_MODES


_PROJECTION_ARCHIVE_VERSIONS = frozenset({96, GENERIC_INDEPENDENT_TRIM_ARCHIVE, GENERIC_APPROXIMATE_PERIODIC_ARCHIVE, GENERIC_APPROXIMATE_CLOSED_ARCHIVE, GENERIC_APPROXIMATE_TRIM_RUNS_ARCHIVE, SPLINE_SECTION_BOUNDARY_ARCHIVE, SPLINE_SECTION_ENDPOINT_ARCHIVE, SPLINE_SECTION_OUTER_CHAMFER_ARCHIVE, SPLINE_SECTION_CHAMFER_OPENINGS_ARCHIVE, POINT_RAY_GEOMETRY_GUIDE_ARCHIVE, PLANAR_ROUND_POINT_ARCHIVE, PLANAR_ELLIPTIC_POINT_ARCHIVE, PLANAR_NATIVE_RAY_ARCHIVE, PLANAR_NATIVE_CLOSEST_ARCHIVE, PLANAR_SPLINE_CLOSEST_ARCHIVE, PLANAR_SPLINE_BOUNDARY_ARCHIVE, PLANAR_SPLINE_BOUNDARY_PIPE_ARCHIVE, PROJECTION_DIRECTION_ARCHIVE, SURFACE_SUPPORT_PROJECTION_ARCHIVE, NESTED_CONIC_SECTION_ARCHIVE, NESTED_NATIVE_SECTION_ARCHIVE,
                                          MULTI_OPENING_TRIM_SECTION_ARCHIVE, DENSE_OPENING_TRIM_SECTION_ARCHIVE, ROUND_OPENING_TRIM_SECTION_ARCHIVE, PLATE_ELLIPSE_TRIM_ARCHIVE, PLATE_ELLIPSE_ROUND_TRIM_ARCHIVE, CYLINDER_AXIAL_RIM_ARCHIVE,
                                          *(version for version, _ in _PROJECTION_ARCHIVE_MODES)})


def _has_detached_intersection_group(manifest):
    from UI.model.sketch_intersection_groups import has_group_section_name

    for args in _feature_records(manifest, 'planar_sketch'):
        entries = args.get('detached_links')
        if not isinstance(entries, list):
            continue
        for item in entries:
            if not isinstance(item, dict) or not isinstance(geometry := item.get('geometry'), dict):
                continue
            if (geometry.get('space') == 'model' and isinstance(edges := geometry.get('edges'), list)
                    and any(isinstance(edge, list) and len(edge) == 2 and has_group_section_name(edge[0])
                            for edge in edges)):
                return True
    return False


def _uses_witnessed_origin_links(manifest, mode=ORIGIN_WITNESS):
    return any(isinstance(links := args.get('links'), list)
               and any(isinstance(link, dict) and link.get('kind') == 'component_origin'
                       and link.get('pose_model') == mode for link in links)
               for args in _feature_records(manifest, 'planar_sketch'))


def _uses_origin_placement_review(manifest):
    return any(isinstance(links := args.get('links'), list) and any(
        isinstance(link, dict) and link.get('kind') == 'component_origin' and ORIGIN_PLACEMENT_REVIEW in link
        for link in links) for args in _feature_records(manifest, 'planar_sketch'))


def _uses_independent_surface_projection(manifest):
    for args in _feature_records(manifest, 'planar_sketch'):
        links = args.get('links')
        if not isinstance(links, list):
            continue
        for link in links:
            if (isinstance(link, dict) and link.get('operation') == 'project_surface'
                    and any(isinstance(ref := link.get(key), dict) and ref.get('kind') == SURFACE_SUPPORT_REFERENCE
                            for key in ('source_face', 'target_face'))):
                return True
    return False


def _uses_face_pair_kinds(manifest,kinds):
    for args in _feature_records(manifest, 'planar_sketch'):
        links = args.get('links')
        if not isinstance(links, list):
            continue
        for link in links:
            if not isinstance(link, dict) or link.get('direction_mode') != 'section_face_pair':
                continue
            for key in ('source_face', 'target_face'):
                ref = link.get(key)
                if not isinstance(ref, dict):
                    continue
                descriptor = ref if ref.get('kind') == SURFACE_SUPPORT_REFERENCE else ref.get('local')
                if isinstance(descriptor, dict) and descriptor.get('geometry') in tuple(kind.name for kind in kinds):
                    return True
    return False


def _uses_nested_intersection(manifest, test=has_nested_section_topology):
    return any(isinstance(links := args.get('links'), list)
               and any(isinstance(link, dict) and link.get('operation') == 'project_surface'
                       and test(link.get('section_topology')) for link in links)
               for args in _feature_records(manifest, 'planar_sketch'))


from UI.model.sketch_face_relink import (ROUND_FACE_RELINK, ROUND_FACE_RELINK_ARCHIVE,
                                         ROUND_FACE_SUPPORT, ROUND_FACE_SUPPORT_ARCHIVE, ROUND_FACE_MULTI_ARCHIVE)


def _round_face_relink_present(manifest, key, *, multiple=False):
    return any(isinstance(links := args.get('links'),list)
               and any(isinstance(link,dict) and key in link and
                       (not multiple or isinstance(link.get('anchors'),list) and len(link['anchors']) > 2) for link in links)
               for args in _feature_records(manifest,'planar_sketch'))


from UI.model.sketch_pipe import (
    EMBEDDED_PIPE_ARCHIVE, EMBEDDED_PIPE_PATH, FIXED_SECTION_PIPE_ARCHIVE, FIXED_SECTION_PIPE_AXIS,
    NATIVE_BEZIER_PIPE_ARCHIVE, NATIVE_BEZIER_PIPE_PATH, NATIVE_C1_PIPE_ARCHIVE, NATIVE_C1_PIPE_PATH,
    NATIVE_PERIODIC_TRIM_PIPE_ARCHIVE, NATIVE_PERIODIC_TRIM_PIPE_PATH, STOCKED_FIXED_SECTION_PIPE_ARCHIVE,
    NATIVE_CLOSED_SPLINE_PIPE_ARCHIVE, NATIVE_CLOSED_SPLINE_PIPE_PATH,
    NATIVE_PARABOLA_PIPE_ARCHIVE, NATIVE_PARABOLA_PIPE_PATH, NATIVE_HYPERBOLA_PIPE_ARCHIVE, NATIVE_HYPERBOLA_PIPE_PATH,
    CYLINDER_SPLINE_RIM_PIPE_ARCHIVE, CYLINDER_SPLINE_RIM_PIPE,
)


def _uses_embedded_pipe_path(manifest):
    return any(EMBEDDED_PIPE_PATH in args for args in _feature_records(manifest,'pipe'))


def _uses_surface_projection_field(manifest, *fields):
    return any(isinstance(links := args.get('links'), list)
               and any(isinstance(link, dict) and link.get('operation') == 'project_surface'
                       and all(field in link for field in fields) for link in links)
               for args in _feature_records(manifest, 'planar_sketch'))


def _uses_projection_construction_direction(manifest):
    return any(isinstance(links := args.get('links'), list)
               and any(isinstance(link, dict) and link.get('operation') == 'project_surface'
                       and PROJECTION_DIRECTION_REFERENCE in link for link in links)
               for args in _feature_records(manifest, 'planar_sketch'))


from UI.model.sketch_exact_orthographic import (
    EXACT_ORTHOGRAPHIC_CONIC, EXACT_ORTHOGRAPHIC_CONIC_ARCHIVE,
    ORTHOGRAPHIC_CONIC_SHADOW, ORTHOGRAPHIC_CONIC_SHADOW_ARCHIVE,
)
from UI.model.sketch_spline_orthographic import (
    EXACT_ORTHOGRAPHIC_PERIODIC, EXACT_ORTHOGRAPHIC_PERIODIC_ARCHIVE,
    EXACT_ORTHOGRAPHIC_PERIODIC_SPAN, EXACT_ORTHOGRAPHIC_PERIODIC_SPAN_ARCHIVE,
    EXACT_ORTHOGRAPHIC_SPLINE, EXACT_ORTHOGRAPHIC_SPLINE_ARCHIVE,
)


from UI.model.sketch_brep_blend_endpoints import BREP_BLEND_ENDS, BREP_BLEND_ENDS_ARCHIVE


def _advanced_projection_archive_version(manifest):
    occurrence_version = ORIGIN_WITNESS_ARCHIVE if _uses_witnessed_origin_links(manifest) else 0
    if _uses_witnessed_origin_links(manifest, LINKED_ORIGIN_WITNESS):
        occurrence_version = LINKED_ORIGIN_ARCHIVE
    if _uses_witnessed_origin_links(manifest, NESTED_ORIGIN_WITNESS):
        occurrence_version = NESTED_ORIGIN_ARCHIVE
    if _uses_witnessed_origin_links(manifest, SHARED_ROOT_ORIGIN_WITNESS):
        occurrence_version = SHARED_ROOT_ORIGIN_ARCHIVE
    if _uses_origin_placement_review(manifest):
        occurrence_version = ORIGIN_PLACEMENT_REVIEW_ARCHIVE
    detached_group_version = 261 if _has_detached_intersection_group(manifest) else 0
    version = max((version for version, modes in _PROJECTION_ARCHIVE_MODES
                   if any(has_sketch_surface_projection_manifest(manifest, mode) for mode in modes)), default=0)
    if any(isinstance(links := args.get('links'), list) and any(
            isinstance(link, dict) and link.get('direction_mode') == TRACKED_GENERIC_TRIM
            and isinstance(owners := link.get(GENERIC_TRIM_ENDPOINTS), list) and len(owners) > 3
            for link in links) for args in _feature_records(manifest, 'planar_sketch')):
        version = max(version, MULTI_OPENING_TRIM_SECTION_ARCHIVE)
    if any(isinstance(links := args.get('links'), list) and any(
            isinstance(link, dict) and link.get('direction_mode') == TRACKED_GENERIC_TRIM
            and isinstance(owners := link.get(GENERIC_TRIM_ENDPOINTS), list) and len(owners) > 5
            for link in links) for args in _feature_records(manifest, 'planar_sketch')):
        version = max(version, DENSE_OPENING_TRIM_SECTION_ARCHIVE)
    surface_support_version = SURFACE_SUPPORT_PROJECTION_ARCHIVE if _uses_independent_surface_projection(manifest) else 0
    freeform_pair_version = FREEFORM_SECTION_ARCHIVE if _uses_face_pair_kinds(manifest,FREEFORM_SECTION_KINDS) else 0
    generated_pair_version=GENERATED_SECTION_ARCHIVE if _uses_face_pair_kinds(manifest,GENERATED_SECTION_KINDS) else 0
    nested_pair_version = NESTED_CONIC_SECTION_ARCHIVE if _uses_nested_intersection(manifest) else 0
    native_pair_version = NESTED_NATIVE_SECTION_ARCHIVE if _uses_nested_intersection(manifest, has_native_planar_topology) else 0
    version = max(version, detached_group_version, occurrence_version, surface_support_version,
                  freeform_pair_version, generated_pair_version, nested_pair_version, native_pair_version)
    for field, revision in ((PLANAR_ROUND_POINT_REGION, PLANAR_ROUND_POINT_ARCHIVE),
                            (PLANAR_ELLIPTIC_POINT_REGION, PLANAR_ELLIPTIC_POINT_ARCHIVE),
                            (PLANAR_NATIVE_RAY_REGION, PLANAR_NATIVE_RAY_ARCHIVE),
                            (PLANAR_NATIVE_CLOSEST_REGION, PLANAR_NATIVE_CLOSEST_ARCHIVE)):
        if _uses_surface_projection_field(manifest, field):
            version = max(version, revision)
    if any(isinstance(links := args.get('links'),list) and any(
            isinstance(link,dict) and link.get('operation') == 'project_surface'
            and PLANAR_NATIVE_CLOSEST_REGION in link
            and native_planar_closest_uses_splines(link[PLANAR_NATIVE_CLOSEST_REGION])
            for link in links) for args in _feature_records(manifest,'planar_sketch')):
        version = max(version, PLANAR_SPLINE_CLOSEST_ARCHIVE)
    if _uses_surface_projection_field(manifest,GENERIC_APPROXIMATE_PERIODIC_CHART):
        version=max(version,GENERIC_APPROXIMATE_PERIODIC_ARCHIVE)
    if _uses_surface_projection_field(manifest,GENERIC_APPROXIMATE_CLOSED_SOURCE):
        version=max(version,GENERIC_APPROXIMATE_CLOSED_ARCHIVE)
    if _uses_surface_projection_field(manifest,GENERIC_APPROXIMATE_TRIM_RUNS):
        version=max(version,GENERIC_APPROXIMATE_TRIM_RUNS_ARCHIVE)
    if _uses_surface_projection_field(manifest,GENERIC_INDEPENDENT_TRIM_WITNESS):
        version=max(version,GENERIC_INDEPENDENT_TRIM_ARCHIVE)
    if _uses_surface_projection_field(manifest, PLANAR_SPLINE_BOUNDARY_WITNESS):
        version = max(version, PLANAR_SPLINE_BOUNDARY_ARCHIVE)
    if _uses_surface_projection_field(manifest, GENERIC_ROUND_OPENING_WITNESSES):
        version = max(version, ROUND_OPENING_TRIM_SECTION_ARCHIVE)
    if _uses_surface_projection_field(manifest, GENERIC_TRIM_PLATE_ELLIPSE):
        version = max(version, PLATE_ELLIPSE_TRIM_ARCHIVE)
    if _uses_surface_projection_field(manifest, GENERIC_TRIM_PLATE_ELLIPSE, GENERIC_ROUND_OPENING_WITNESSES):
        version = max(version, PLATE_ELLIPSE_ROUND_TRIM_ARCHIVE)
    if _uses_surface_projection_field(manifest, CYLINDER_AXIAL_RIM_WITNESS):
        version = max(version, CYLINDER_AXIAL_RIM_ARCHIVE)
    if _uses_surface_projection_field(manifest, SPLINE_SECTION_BOUNDARY_IDENTITY):
        version = max(version, SPLINE_SECTION_BOUNDARY_ARCHIVE)
    if _uses_surface_projection_field(manifest, SPLINE_SECTION_ENDPOINT_OWNERS):
        version = max(version, SPLINE_SECTION_ENDPOINT_ARCHIVE)
    if _uses_surface_projection_field(manifest, SPLINE_SECTION_OUTER_CHAMFER):
        version = max(version, SPLINE_SECTION_OUTER_CHAMFER_ARCHIVE)
    if _uses_surface_projection_field(manifest, SPLINE_SECTION_OUTER_CHAMFER, SPLINE_SECTION_BOUNDARY_IDENTITY):
        version = max(version, SPLINE_SECTION_CHAMFER_OPENINGS_ARCHIVE)
    if _uses_projection_construction_direction(manifest):
        version = max(version, PROJECTION_DIRECTION_ARCHIVE)
    if any(isinstance(links:=args.get('links'),list) and any(
            isinstance(link,dict) and link.get('direction_mode') in RATIONAL_SURFACE_RAY_MODES
            and isinstance(reference:=link.get(PROJECTION_DIRECTION_REFERENCE),dict)
            and ('curve' in reference or 'model' in reference) for link in links)
            for args in _feature_records(manifest,'planar_sketch')):
        version = max(version,POINT_RAY_GEOMETRY_GUIDE_ARCHIVE)
    if _round_face_relink_present(manifest, ROUND_FACE_RELINK):
        version = max(version, ROUND_FACE_RELINK_ARCHIVE)
    if _round_face_relink_present(manifest, ROUND_FACE_SUPPORT):
        version = max(version, ROUND_FACE_SUPPORT_ARCHIVE)
    if _round_face_relink_present(manifest, ROUND_FACE_RELINK, multiple=True):
        version = max(version, ROUND_FACE_MULTI_ARCHIVE)
    if _uses_embedded_pipe_path(manifest):
        version = max(version, EMBEDDED_PIPE_ARCHIVE)
    for args in _feature_records(manifest, 'pipe'):
        if FIXED_SECTION_PIPE_AXIS in args:
            revision = STOCKED_FIXED_SECTION_PIPE_ARCHIVE if 'base_id' in args else FIXED_SECTION_PIPE_ARCHIVE
            version = max(version, revision)
    if any(NATIVE_BEZIER_PIPE_PATH in args for args in _feature_records(manifest, 'pipe')):
        version = max(version, NATIVE_BEZIER_PIPE_ARCHIVE)
    if any(NATIVE_BEZIER_PIPE_PATH in args and isinstance(path := args.get('path'),list)
           and len(path)==1 and isinstance(ref := path[0],list) and len(ref)==2
           and isinstance(ref[1],str) and ref[1].startswith('derived:') and ref[1].endswith(':curve')
           for args in _feature_records(manifest,'pipe')):
        version = max(version, PLANAR_SPLINE_BOUNDARY_PIPE_ARCHIVE)
    if any(NATIVE_C1_PIPE_PATH in args for args in _feature_records(manifest, 'pipe')):
        version = max(version, NATIVE_C1_PIPE_ARCHIVE)
    if any(NATIVE_CLOSED_SPLINE_PIPE_PATH in args for args in _feature_records(manifest, 'pipe')):
        version=max(version,NATIVE_CLOSED_SPLINE_PIPE_ARCHIVE)
    if any(NATIVE_PERIODIC_TRIM_PIPE_PATH in args for args in _feature_records(manifest, 'pipe')):
        version = max(version, NATIVE_PERIODIC_TRIM_PIPE_ARCHIVE)
    if any(NATIVE_PARABOLA_PIPE_PATH in args for args in _feature_records(manifest, 'pipe')):
        version = max(version, NATIVE_PARABOLA_PIPE_ARCHIVE)
    if any(NATIVE_HYPERBOLA_PIPE_PATH in args for args in _feature_records(manifest, 'pipe')):
        version = max(version, NATIVE_HYPERBOLA_PIPE_ARCHIVE)
    if any(CYLINDER_SPLINE_RIM_PIPE in args for args in _feature_records(manifest, 'pipe')):
        version = max(version, CYLINDER_SPLINE_RIM_PIPE_ARCHIVE)
    for marker, revision in ((EXACT_ORTHOGRAPHIC_CONIC, EXACT_ORTHOGRAPHIC_CONIC_ARCHIVE),
                             (EXACT_ORTHOGRAPHIC_SPLINE, EXACT_ORTHOGRAPHIC_SPLINE_ARCHIVE),
                             (EXACT_ORTHOGRAPHIC_PERIODIC, EXACT_ORTHOGRAPHIC_PERIODIC_ARCHIVE),
                             (EXACT_ORTHOGRAPHIC_PERIODIC_SPAN, EXACT_ORTHOGRAPHIC_PERIODIC_SPAN_ARCHIVE),
                             (BREP_BLEND_ENDS, BREP_BLEND_ENDS_ARCHIVE),
                             (ORTHOGRAPHIC_CONIC_SHADOW, ORTHOGRAPHIC_CONIC_SHADOW_ARCHIVE)):
        if any(isinstance(links := args.get('links'), list)
               and any(isinstance(link, dict) and marker in link for link in links)
               for args in _feature_records(manifest, 'planar_sketch')):
            version = max(version, revision)
    if version < 96 and any(isinstance(links := args.get('links'), list)
                             and any(isinstance(link, dict) and link.get('kind') == 'component_origin'
                                     for link in links)
                             for args in _feature_records(manifest, 'planar_sketch')):
        return 96
    return version


from UI.model.surface_construction_axis import (
    CURVED_SURFACE_AXIS_ARCHIVE, CURVED_SURFACE_AXIS_METHODS, SURFACE_AXIS_ARCHIVE, PLANAR_SURFACE_AXIS_METHODS,
    SURFACE_SKETCH_ARCHIVE, SURFACE_SKETCH_PLANE, SURFACE_OFFSET_ARCHIVE, SURFACE_OFFSET_METHODS,
    SURFACE_ANGLE_ARCHIVE, SURFACE_ANGLE_PLANE, SURFACE_MIDPLANE, SURFACE_SUPPORT_CONSTRUCTION_ARCHIVE,
    SURFACE_TANGENT_ARCHIVE, SURFACE_TANGENT_PLANE, SURFACE_THREE_PLANES_POINT,
    SURFACE_EDGE_CONSTRUCTION_ARCHIVE, SURFACE_EDGE_PLANE_POINT, SURFACE_PERPENDICULAR_PLANE,
)
from UI.model.spline_construction_normal import AXIS_NORMAL_SPLINE, SPLINE_NORMAL_ARCHIVE
from UI.model.spline_edge_plane_point import POINT_SPLINE_PLANE, SPLINE_POINT_ARCHIVE
from UI.model.spline_line_point import LINE_SPLINE_POINT_ARCHIVE, POINT_LINE_SPLINE
from UI.model.conic_spline_point import CONIC_SPLINE_POINT_ARCHIVE, POINT_CONIC_SPLINE
from UI.model.spline_pair_point import POINT_TWO_NATIVE_SPLINES, TWO_NATIVE_SPLINE_POINT_ARCHIVE
from UI.model.reviewed_circle_point import POINT_REVIEWED_CIRCLE_PAIR, REVIEWED_CIRCLE_PAIR_ARCHIVE
from UI.model.reviewed_line_conic import POINT_REVIEWED_LINE_CONIC, REVIEWED_LINE_CONIC_ARCHIVE
from UI.model.reviewed_nonparallel_conics import POINT_REVIEWED_NONPARALLEL_CONICS, REVIEWED_NONPARALLEL_CONICS_ARCHIVE
from UI.model.extended_line_point import EXTENDED_LINE_POINT_ARCHIVE, POINT_EXTENDED_LINES
from UI.model.extended_line_conic_point import EXTENDED_LINE_CONIC_ARCHIVE, POINT_EXTENDED_LINE_CONIC
from UI.model.extended_arc_line_point import EXTENDED_ARC_LINE_ARCHIVE, POINT_EXTENDED_ARC_LINE
from UI.model.conic_center_point import CONIC_CENTER_ARCHIVE, POINT_CONIC_CENTER
from UI.model.conic_face_center import CONIC_FACE_CENTER_ARCHIVE, POINT_CONIC_FACE_CENTER
from UI.model.sketch_line_snap import PROJECTED_ORIGIN_COINCIDENT, PROJECTED_ORIGIN_SNAP_ARCHIVE
from UI.model.closed_conic_path import (
    CLOSED_PATH_PLANE_ARCHIVE,CLOSED_PATH_POINT_ARCHIVE,PLANE_CLOSED_PATH,POINT_CLOSED_PATH,
)


from UI.model.closed_fit_path import CLOSED_FIT_ARCHIVE, PLANE_CLOSED_FIT, POINT_CLOSED_FIT
from UI.model.closed_mixed_path import CLOSED_MIXED_ARCHIVE, PLANE_CLOSED_MIXED, POINT_CLOSED_MIXED
from UI.model.assembly_context import (CONTEXT_ARC_ARCHIVE, CONTEXT_ARC_METHOD,
                                      CONTEXT_CIRCLE_ARCHIVE, CONTEXT_CIRCLE_METHOD,
                                      CONTEXT_SEGMENT_ARCHIVE, CONTEXT_SEGMENT_METHOD)
from UI.model.closed_solid_path import CLOSED_SOLID_CHAIN_ARCHIVE, PLANE_CLOSED_SOLID, POINT_CLOSED_SOLID
from UI.model.closed_spline_path import CLOSED_SPLINE_ARCHIVE, PLANE_CLOSED_SPLINE, POINT_CLOSED_SPLINE


from UI.model.surface_center_point import SURFACE_CENTER_POINT, SURFACE_CENTER_POINT_ARCHIVE


from UI.model.split_body_planes import SURFACE_SPLIT_PLANES_ARCHIVE, surface_split_tool_ids
from UI.model.entity_mirror import SURFACE_PLANE_MIRROR_ARCHIVE
from UI.model.surface_body_mirror import INDEPENDENT_SURFACE_MIRROR_ARCHIVE
from UI.model.surface_construction_axis import SURFACE_PLANE


from UI.model.inline_spatial_path import INLINE_CHAIN_ARCHIVE, INLINE_CHAIN_END, INLINE_PATH_ARCHIVE, INLINE_PATH_END
from UI.model.mixed_spatial_path import (
    MIXED_SPATIAL_PATH_ARCHIVE, MIXED_SPATIAL_PATH_END, SPLINE_SPATIAL_PATH_ARCHIVE, SPLINE_SPATIAL_PATH_END,
)

from UI.model.reverse_spatial_path import (
    REVERSE_PATH_ARCHIVE, REVERSE_PATH_END, REVERSE_SINGLE_ARCHIVE, REVERSE_SINGLE_END,
)

from UI.model.lost_sketch_face_support import PRESERVED_LOST_FACE_SUPPORT, LOST_FACE_SUPPORT_ARCHIVE
_CONSTRUCTION_ARCHIVE_VERSIONS = (LOST_FACE_SUPPORT_ARCHIVE, REVERSE_SINGLE_ARCHIVE, REVERSE_PATH_ARCHIVE, SPLINE_SPATIAL_PATH_ARCHIVE, MIXED_SPATIAL_PATH_ARCHIVE, INLINE_CHAIN_ARCHIVE, INLINE_PATH_ARCHIVE, 115, 116, 117, 118, 173, 177, 178, 179, 184, 185, 204, 206, 207, CONTEXT_SEGMENT_ARCHIVE, CONTEXT_ARC_ARCHIVE, CONTEXT_CIRCLE_ARCHIVE, SPLINE_NORMAL_ARCHIVE, SPLINE_POINT_ARCHIVE, LINE_SPLINE_POINT_ARCHIVE, CONIC_SPLINE_POINT_ARCHIVE, TWO_NATIVE_SPLINE_POINT_ARCHIVE, REVIEWED_CIRCLE_PAIR_ARCHIVE, REVIEWED_LINE_CONIC_ARCHIVE, REVIEWED_NONPARALLEL_CONICS_ARCHIVE, EXTENDED_LINE_POINT_ARCHIVE, EXTENDED_LINE_CONIC_ARCHIVE, EXTENDED_ARC_LINE_ARCHIVE, CONIC_CENTER_ARCHIVE, CONIC_FACE_CENTER_ARCHIVE, PROJECTED_ORIGIN_SNAP_ARCHIVE, CLOSED_PATH_POINT_ARCHIVE, CLOSED_PATH_PLANE_ARCHIVE, CLOSED_SPLINE_ARCHIVE, CLOSED_FIT_ARCHIVE, CLOSED_MIXED_ARCHIVE, CLOSED_SOLID_CHAIN_ARCHIVE, SURFACE_AXIS_ARCHIVE, CURVED_SURFACE_AXIS_ARCHIVE, SURFACE_SKETCH_ARCHIVE, SURFACE_OFFSET_ARCHIVE, SURFACE_SUPPORT_CONSTRUCTION_ARCHIVE, SURFACE_ANGLE_ARCHIVE, SURFACE_TANGENT_ARCHIVE, SURFACE_EDGE_CONSTRUCTION_ARCHIVE, SURFACE_CENTER_POINT_ARCHIVE, SURFACE_SPLIT_PLANES_ARCHIVE, SURFACE_PLANE_MIRROR_ARCHIVE, INDEPENDENT_SURFACE_MIRROR_ARCHIVE)


def _sketch_construction_archive_version(manifest):
    from UI.model.assembly_context import (CONTEXT_AXIS_ARCHIVE, CONTEXT_AXIS_METHOD,
                                          CONTEXT_PLANE_ARCHIVE, CONTEXT_PLANE_METHOD, MULTI_CONTEXT_ARCHIVE)
    from UI.model.construction_geometry import (
        AXIS_NORMAL_CONE_TORUS, AXIS_NORMAL_CURVED, PERPENDICULAR_PLANE_AXIS,
        POINT_CONIC_PLANE, POINT_LINE_CONIC, POINT_TWO_CIRCLES, POINT_TWO_CONICS,
    )
    from UI.model.plane_along_path import PATH_CHAIN

    versions = {
        ('datum_plane', PERPENDICULAR_PLANE_AXIS): 115,
        ('datum_axis', AXIS_NORMAL_CURVED): 173,
        ('datum_axis', AXIS_NORMAL_CONE_TORUS): 179,
        ('datum_plane', SURFACE_SKETCH_PLANE): SURFACE_SKETCH_ARCHIVE,
        ('datum_plane', SURFACE_PERPENDICULAR_PLANE): SURFACE_EDGE_CONSTRUCTION_ARCHIVE,
        ('datum_point', SURFACE_CENTER_POINT): SURFACE_CENTER_POINT_ARCHIVE,
        ('datum_point', SURFACE_EDGE_PLANE_POINT): SURFACE_EDGE_CONSTRUCTION_ARCHIVE,
        ('datum_plane', SURFACE_TANGENT_PLANE): SURFACE_TANGENT_ARCHIVE,
        ('datum_plane', SURFACE_ANGLE_PLANE): SURFACE_ANGLE_ARCHIVE,
        ('datum_plane', SURFACE_MIDPLANE): SURFACE_SUPPORT_CONSTRUCTION_ARCHIVE,
        ('datum_point', SURFACE_THREE_PLANES_POINT): SURFACE_SUPPORT_CONSTRUCTION_ARCHIVE,
        **{('datum_plane', method): SURFACE_OFFSET_ARCHIVE for method in SURFACE_OFFSET_METHODS},
        **{('datum_axis', method): SURFACE_AXIS_ARCHIVE for method in PLANAR_SURFACE_AXIS_METHODS},
        **{('datum_axis', method): CURVED_SURFACE_AXIS_ARCHIVE for method in CURVED_SURFACE_AXIS_METHODS},
        ('datum_axis', AXIS_NORMAL_SPLINE): SPLINE_NORMAL_ARCHIVE,
        ('datum_point', POINT_CONIC_PLANE): 177,
        ('datum_point', POINT_SPLINE_PLANE): SPLINE_POINT_ARCHIVE,
        ('datum_point', POINT_LINE_CONIC): 178,
        ('datum_point', POINT_LINE_SPLINE): LINE_SPLINE_POINT_ARCHIVE,
        ('datum_point', POINT_CONIC_SPLINE): CONIC_SPLINE_POINT_ARCHIVE,
        ('datum_point', POINT_TWO_NATIVE_SPLINES): TWO_NATIVE_SPLINE_POINT_ARCHIVE,
        ('datum_point', POINT_REVIEWED_CIRCLE_PAIR): REVIEWED_CIRCLE_PAIR_ARCHIVE,
        ('datum_point', POINT_REVIEWED_LINE_CONIC): REVIEWED_LINE_CONIC_ARCHIVE,
        ('datum_point', POINT_REVIEWED_NONPARALLEL_CONICS): REVIEWED_NONPARALLEL_CONICS_ARCHIVE,
        ('datum_point', POINT_EXTENDED_LINES): EXTENDED_LINE_POINT_ARCHIVE,
        ('datum_point', POINT_EXTENDED_LINE_CONIC): EXTENDED_LINE_CONIC_ARCHIVE,
        ('datum_point', POINT_EXTENDED_ARC_LINE): EXTENDED_ARC_LINE_ARCHIVE,
        ('datum_point', POINT_CONIC_CENTER): CONIC_CENTER_ARCHIVE,
        ('datum_point', POINT_CONIC_FACE_CENTER): CONIC_FACE_CENTER_ARCHIVE,
        ('datum_point', POINT_CLOSED_PATH): CLOSED_PATH_POINT_ARCHIVE,
        ('datum_plane', PLANE_CLOSED_PATH): CLOSED_PATH_PLANE_ARCHIVE,
        ('datum_point', POINT_CLOSED_SPLINE): CLOSED_SPLINE_ARCHIVE,
        ('datum_plane', PLANE_CLOSED_SPLINE): CLOSED_SPLINE_ARCHIVE,
        ('datum_point', POINT_CLOSED_FIT): CLOSED_FIT_ARCHIVE,
        ('datum_plane', PLANE_CLOSED_FIT): CLOSED_FIT_ARCHIVE,
        ('datum_point', POINT_CLOSED_MIXED): CLOSED_MIXED_ARCHIVE,
        ('datum_plane', PLANE_CLOSED_MIXED): CLOSED_MIXED_ARCHIVE,
        ('datum_point', POINT_CLOSED_SOLID): CLOSED_SOLID_CHAIN_ARCHIVE,
        ('datum_plane', PLANE_CLOSED_SOLID): CLOSED_SOLID_CHAIN_ARCHIVE,
        ('datum_point', POINT_TWO_CIRCLES): 185,
        ('datum_point', POINT_TWO_CONICS): 204,
        ('datum_plane', CONTEXT_PLANE_METHOD): CONTEXT_PLANE_ARCHIVE,
        ('datum_axis', CONTEXT_AXIS_METHOD): CONTEXT_AXIS_ARCHIVE,
        ('spatial_sketch', CONTEXT_SEGMENT_METHOD): CONTEXT_SEGMENT_ARCHIVE,
        ('spatial_sketch', CONTEXT_ARC_METHOD): CONTEXT_ARC_ARCHIVE,
        ('spatial_sketch', CONTEXT_CIRCLE_METHOD): CONTEXT_CIRCLE_ARCHIVE,
    }
    version = MULTI_CONTEXT_ARCHIVE if _assembly_context_point_count(manifest) > 1 else 0
    if any(PRESERVED_LOST_FACE_SUPPORT in args for args in _feature_records(manifest, 'datum_plane')):
        version=max(version,LOST_FACE_SUPPORT_ARCHIVE)
    if any(surface_split_tool_ids(args) for args in _feature_records(manifest, 'split_body')):
        version = max(version, SURFACE_SPLIT_PLANES_ARCHIVE)
    if any(isinstance(support := args.get('support'), dict) and support.get('kind') == SURFACE_PLANE
           for kind in ('construction_mirror', 'material_mirror') for args in _feature_records(manifest, kind)):
        version = max(version, SURFACE_PLANE_MIRROR_ARCHIVE)
    if any(isinstance(support := args.get('support'), dict) and support.get('kind') == SURFACE_PLANE
           for args in _feature_records(manifest, 'surface_body_mirror')):
        version = max(version, INDEPENDENT_SURFACE_MIRROR_ARCHIVE)
    for kind in ('datum_plane', 'datum_axis', 'datum_point', 'spatial_sketch'):
        for args in _feature_records(manifest, kind):
            method = args.get('method')
            if not isinstance(method, str):
                continue
            required = versions.get((kind, method), 0)
            if args.get(PATH_CHAIN) is True and method in ('plane_along_path', 'point_along_path'):
                refs = args.get('references')
                required = (118 if isinstance(refs, list) and refs and isinstance(refs[0], dict)
                            and refs[0].get('kind') == 'edge' else 117 if 'object_offset' in args else 116)
            refs = args.get('references')
            if method in ('plane_along_path', 'point_along_path') and isinstance(refs, list):
                reference_kinds = [ref.get('kind') for ref in refs if isinstance(ref, dict)]
                for marker, archive in ((INLINE_PATH_END, INLINE_PATH_ARCHIVE),
                                        (INLINE_CHAIN_END, INLINE_CHAIN_ARCHIVE),
                                        (MIXED_SPATIAL_PATH_END, MIXED_SPATIAL_PATH_ARCHIVE),
                                        (SPLINE_SPATIAL_PATH_END, SPLINE_SPATIAL_PATH_ARCHIVE),
                                        (REVERSE_PATH_END, REVERSE_PATH_ARCHIVE),
                                        (REVERSE_SINGLE_END, REVERSE_SINGLE_ARCHIVE)):
                    if marker in reference_kinds:
                        required = max(required, archive)
            version = max(version, required)
    if any(entry.get('kind') == PROJECTED_ORIGIN_COINCIDENT
           for args in _feature_records(manifest, 'planar_sketch')
           for entry in (args.get('constraints') if isinstance(args.get('constraints'), list) else ())
           if isinstance(entry, dict)):
        version = max(version, PROJECTED_ORIGIN_SNAP_ARCHIVE)
    return version


from UI.model.form_box import (FORM_BOX_INWARD_UV, FORM_BOX_INWARD_UV_ARCHIVE,
                               FORM_BOX_AXIS_KNOTS, FORM_BOX_AXIS_KNOTS_ARCHIVE)

from UI.model.form_box_solid_output import FORM_BOX_SOLID_ARCHIVE, FORM_BOX_SOLID_KIND

from UI.model.form_plane_cross_refinement import FORM_PLANE_LOCAL_CROSS, FORM_PLANE_LOCAL_CROSS_ARCHIVE
from UI.model.form_plane_local_lattice import (FORM_PLANE_LOCAL_LATTICE, FORM_PLANE_LOCAL_LATTICE_ARCHIVE,
                                                FORM_PLANE_DOUBLE_COLUMN_ARCHIVE, FORM_PLANE_EXTENDED_LATTICE_ARCHIVE, lattice_archive)
from UI.model.form_bridge_output import FORM_BRIDGE_OUTPUT_KIND, FORM_BRIDGE_OUTPUT_ARCHIVE
from UI.model.form_bridge_chain import FORM_BRIDGE_CHAIN_KIND, FORM_BRIDGE_CHAIN_ARCHIVE
from UI.model.form_chain_surface import (
    FORM_CHAIN_SHELL_ARCHIVE, FORM_CHAIN_SHELL_KIND, FORM_CHAIN_SURFACE_ARCHIVE, FORM_CHAIN_SURFACE_KIND,
)
from UI.model.form_bridge_quilt import FORM_BRIDGE_QUILT_KIND, FORM_BRIDGE_QUILT_ARCHIVE
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND, FORM_PLANE_OUTPUT_ARCHIVE
from UI.model.form_plane_mosaic import FORM_MOSAIC_KIND, FORM_MOSAIC_ARCHIVE
from UI.model.form_t_junction import FORM_T_JUNCTION_KIND, FORM_T_JUNCTION_ARCHIVE
from UI.model.form_plane_local_tensor_basis import FORM_PLANE_LOCAL_TENSOR_BASIS,FORM_PLANE_LOCAL_TENSOR_ARCHIVE
from UI.model.form_plane_local_tensor_mesh import FORM_PLANE_LOCAL_TENSOR_MESH,FORM_PLANE_LOCAL_TENSOR_MESH_ARCHIVE
from UI.model.form_plane_t_mesh import FORM_PLANE_T_MESH, FORM_PLANE_T_MESH_ARCHIVE, T_MESH_HOLES, T_MESH_HOLES_ARCHIVE
from UI.model.form_plane_row_mesh import (FORM_PLANE_ROW_MESH, FORM_PLANE_ROW_MESH_ARCHIVE,
                                          FORM_PLANE_ROW_MESH_AXIS, FORM_PLANE_COLUMN_MESH_ARCHIVE)
from UI.model.form_plane import (
    FORM_PLANE_WEIGHTED_ARCHIVE, FORM_PLANE_WEIGHTED_LOCAL_ARCHIVE, FORM_PLANE_WEIGHTED_POINT_ARCHIVE,
    FORM_PLANE_LOCAL_COLUMN, FORM_PLANE_LOCAL_COLUMN_ARCHIVE,
    weighted_form_plane_archive,
    DIRECTIONAL_FORM_POINT_ARCHIVE, INDEPENDENT_FORM_POINT_ARCHIVE, SHIFTED_INTERIOR_FORM_ARCHIVE,
    directional_form_point, moved_interior_form_point, shifted_interior_form_point,
)
from UI.model.form_plane_point_pair import (
    POINT_PAIR_ARCHIVE, POINT_PAIR_AXIS, POINT_PAIR_AXIS_ARCHIVE, POINT_PAIR_OBLIQUE_ARCHIVE, POINT_PAIR_JOINT_ARCHIVE,
    pair_axis_archive, point_pair_used,
)
from UI.model.form_transverse_crease_bridge import (
    MIXED_DONOR_CREASE, MIXED_DONOR_CREASE_ARCHIVE, TRANSVERSE_DONOR_CREASE, TRANSVERSE_DONOR_CREASE_ARCHIVE,
)
from UI.model.form_warped_bridge import (
    WARPED_BRIDGE, WARPED_BRIDGE_ARCHIVE, CURVATURE_BRIDGE, CURVATURE_BRIDGE_ARCHIVE,
    DONOR_CREASE_BRIDGE, DONOR_CREASE_BRIDGE_ARCHIVE,
)
from UI.model.form_shared_box import (SHARED_VOLUME_CAGE, SHARED_BOX_ARCHIVE, SHARED_EXTENDED_CAGE, SHARED_EXTENDED_ARCHIVE,
                                     SHARED_CREASE_CAGE, SHARED_CREASE_ARCHIVE, SHARED_WEIGHTED_CAGE, SHARED_WEIGHTED_ARCHIVE,
                                     SHARED_PARALLEL_CREASES, SHARED_PARALLEL_CREASE_ARCHIVE,
                                     SHARED_CROSSED_CREASES, SHARED_CROSSED_CREASE_ARCHIVE, SHARED_LOCAL_CREASE, SHARED_LOCAL_CREASE_ARCHIVE,
                                     SHARED_PAIRED_LOCAL_CREASES, SHARED_PAIRED_LOCAL_CREASE_ARCHIVE,
                                     SHARED_CROSSED_LOCAL_CREASES, SHARED_CROSSED_LOCAL_CREASE_ARCHIVE)
from UI.model.multi_rail_patch import (MULTI_RAILS, MULTI_RAIL_PATCH_ARCHIVE, RAIL_POINTS, RAIL_POINT_PATCH_ARCHIVE, NATIVE_RAILS, NATIVE_RAIL_PATCH_ARCHIVE)

_FORM_ARCHIVE_VERSIONS = (150, 151, 154, 193, 194, 211, SHIFTED_INTERIOR_FORM_ARCHIVE, INDEPENDENT_FORM_POINT_ARCHIVE, DIRECTIONAL_FORM_POINT_ARCHIVE, POINT_PAIR_ARCHIVE, POINT_PAIR_AXIS_ARCHIVE, POINT_PAIR_OBLIQUE_ARCHIVE, POINT_PAIR_JOINT_ARCHIVE, FORM_BOX_INWARD_UV_ARCHIVE,
                           FORM_BOX_AXIS_KNOTS_ARCHIVE, WARPED_BRIDGE_ARCHIVE, CURVATURE_BRIDGE_ARCHIVE, DONOR_CREASE_BRIDGE_ARCHIVE, TRANSVERSE_DONOR_CREASE_ARCHIVE, MIXED_DONOR_CREASE_ARCHIVE, SHARED_BOX_ARCHIVE, MULTI_RAIL_PATCH_ARCHIVE, RAIL_POINT_PATCH_ARCHIVE, NATIVE_RAIL_PATCH_ARCHIVE, SHARED_EXTENDED_ARCHIVE, SHARED_CREASE_ARCHIVE, SHARED_PARALLEL_CREASE_ARCHIVE, SHARED_CROSSED_CREASE_ARCHIVE, SHARED_LOCAL_CREASE_ARCHIVE, SHARED_PAIRED_LOCAL_CREASE_ARCHIVE, SHARED_CROSSED_LOCAL_CREASE_ARCHIVE, SHARED_WEIGHTED_ARCHIVE, FORM_PLANE_WEIGHTED_ARCHIVE, FORM_PLANE_WEIGHTED_LOCAL_ARCHIVE, FORM_PLANE_WEIGHTED_POINT_ARCHIVE,
                           FORM_PLANE_LOCAL_COLUMN_ARCHIVE, FORM_PLANE_LOCAL_CROSS_ARCHIVE, FORM_PLANE_OUTPUT_ARCHIVE, FORM_BRIDGE_OUTPUT_ARCHIVE, FORM_BRIDGE_QUILT_ARCHIVE, FORM_BRIDGE_CHAIN_ARCHIVE, FORM_CHAIN_SURFACE_ARCHIVE, FORM_CHAIN_SHELL_ARCHIVE, FORM_PLANE_LOCAL_LATTICE_ARCHIVE, FORM_PLANE_DOUBLE_COLUMN_ARCHIVE, FORM_PLANE_EXTENDED_LATTICE_ARCHIVE, FORM_BOX_SOLID_ARCHIVE, FORM_MOSAIC_ARCHIVE, FORM_PLANE_ROW_MESH_ARCHIVE, FORM_PLANE_COLUMN_MESH_ARCHIVE, FORM_T_JUNCTION_ARCHIVE, FORM_PLANE_LOCAL_TENSOR_ARCHIVE, FORM_PLANE_LOCAL_TENSOR_MESH_ARCHIVE, FORM_PLANE_T_MESH_ARCHIVE,
                           T_MESH_HOLES_ARCHIVE)


def _form_archive_version(manifest):
    from UI.model.form_bridge import UNION_TRANSVERSE

    version = 0
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for step in graph['features']:
            if not isinstance(step, dict) or not isinstance(args := step.get('parameters'), dict):
                continue
            kind = step.get('kind')
            required = 0
            if kind in ('bezier_surface', 'patch_rectangular_bezier_rail'):
                required = (NATIVE_RAIL_PATCH_ARCHIVE if kind == 'patch_rectangular_bezier_rail' and NATIVE_RAILS in args
                            else RAIL_POINT_PATCH_ARCHIVE if kind == 'patch_rectangular_bezier_rail' and RAIL_POINTS in args
                            else MULTI_RAIL_PATCH_ARCHIVE if kind == 'patch_rectangular_bezier_rail' and MULTI_RAILS in args else 150)
            elif kind == 'form_box':
                required = (SHARED_CROSSED_LOCAL_CREASE_ARCHIVE if SHARED_CROSSED_LOCAL_CREASES in args else
                            SHARED_PAIRED_LOCAL_CREASE_ARCHIVE if SHARED_PAIRED_LOCAL_CREASES in args else
                            SHARED_LOCAL_CREASE_ARCHIVE if SHARED_LOCAL_CREASE in args else
                            SHARED_CROSSED_CREASE_ARCHIVE if SHARED_CROSSED_CREASES in args else
                            SHARED_PARALLEL_CREASE_ARCHIVE if SHARED_PARALLEL_CREASES in args else
                            SHARED_WEIGHTED_ARCHIVE if SHARED_WEIGHTED_CAGE in args else
                            SHARED_CREASE_ARCHIVE if SHARED_CREASE_CAGE in args else
                            SHARED_EXTENDED_ARCHIVE if SHARED_EXTENDED_CAGE in args else
                            SHARED_BOX_ARCHIVE if SHARED_VOLUME_CAGE in args else
                            FORM_BOX_AXIS_KNOTS_ARCHIVE if FORM_BOX_AXIS_KNOTS in args else
                            FORM_BOX_INWARD_UV_ARCHIVE if FORM_BOX_INWARD_UV in args else 151)
            elif kind == 'form_plane':
                required = (T_MESH_HOLES_ARCHIVE if T_MESH_HOLES in args else
                            FORM_PLANE_T_MESH_ARCHIVE if FORM_PLANE_T_MESH in args else
                            FORM_PLANE_LOCAL_TENSOR_MESH_ARCHIVE if FORM_PLANE_LOCAL_TENSOR_MESH in args else
                            FORM_PLANE_LOCAL_TENSOR_ARCHIVE if FORM_PLANE_LOCAL_TENSOR_BASIS in args else
                            FORM_PLANE_COLUMN_MESH_ARCHIVE if FORM_PLANE_ROW_MESH_AXIS in args else
                            FORM_PLANE_ROW_MESH_ARCHIVE if FORM_PLANE_ROW_MESH in args else
                            lattice_archive(args) if FORM_PLANE_LOCAL_LATTICE in args else
                            FORM_PLANE_LOCAL_CROSS_ARCHIVE if FORM_PLANE_LOCAL_CROSS in args else
                            FORM_PLANE_LOCAL_COLUMN_ARCHIVE if FORM_PLANE_LOCAL_COLUMN in args else
                            weighted_level if (weighted_level := weighted_form_plane_archive(args)) else
                            pair_axis_archive(args) if POINT_PAIR_AXIS in args else
                            POINT_PAIR_ARCHIVE if point_pair_used(args) else
                            DIRECTIONAL_FORM_POINT_ARCHIVE if directional_form_point(args) else
                            INDEPENDENT_FORM_POINT_ARCHIVE if moved_interior_form_point(args) else
                            SHIFTED_INTERIOR_FORM_ARCHIVE if shifted_interior_form_point(args) else
                            211 if 'extension_side' in args else 193 if 'creases' in args else 151)
            elif kind == FORM_BOX_SOLID_KIND:
                required = FORM_BOX_SOLID_ARCHIVE
            elif kind == FORM_MOSAIC_KIND:
                required = FORM_MOSAIC_ARCHIVE
            elif kind == FORM_T_JUNCTION_KIND:
                required = FORM_T_JUNCTION_ARCHIVE
            elif kind == FORM_PLANE_OUTPUT_KIND:
                required = FORM_PLANE_OUTPUT_ARCHIVE
            elif kind == FORM_BRIDGE_OUTPUT_KIND:
                required = FORM_BRIDGE_OUTPUT_ARCHIVE
            elif kind == FORM_BRIDGE_QUILT_KIND:
                required = FORM_BRIDGE_QUILT_ARCHIVE
            elif kind == FORM_BRIDGE_CHAIN_KIND:
                required = FORM_BRIDGE_CHAIN_ARCHIVE
            elif kind == FORM_CHAIN_SHELL_KIND:
                required = FORM_CHAIN_SHELL_ARCHIVE
            elif kind == FORM_CHAIN_SURFACE_KIND:
                required = FORM_CHAIN_SURFACE_ARCHIVE
            elif kind == 'form_bridge':
                required = (MIXED_DONOR_CREASE_ARCHIVE if MIXED_DONOR_CREASE in args else
                            TRANSVERSE_DONOR_CREASE_ARCHIVE if TRANSVERSE_DONOR_CREASE in args else
                            DONOR_CREASE_BRIDGE_ARCHIVE if DONOR_CREASE_BRIDGE in args else
                            CURVATURE_BRIDGE_ARCHIVE if CURVATURE_BRIDGE in args else
                            WARPED_BRIDGE_ARCHIVE if WARPED_BRIDGE in args else
                            194 if UNION_TRANSVERSE in args else 154)
            version = max(version, required)
    return version


_DRAWING_VIEWS = ('drawing_base_view', 'drawing_projected_view', 'drawing_section_view', 'drawing_detail_view')
_LEGACY_DRAWING_ARCHIVE_VERSIONS = (82, 98)


def _legacy_drawing_archive_version(manifest):
    """Recognize the two former versions of unchanged native drawing records."""
    if not has_component_manifest(manifest, _DRAWING_VIEWS):
        return 0
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(steps := graph.get('features'), list):
            continue
        parents = set()
        for step in steps:
            if (isinstance(step, dict) and step.get('kind') == 'drawing_projected_view'
                    and isinstance(parent := step.get('input_id'), str)):
                # The original writer counted suppressed records too.
                if parent in parents:
                    return 98
                parents.add(parent)
    return 82

_DRAWING_ANNOTATIONS_ARCHIVE_VERSION = 258
_DRAWING_ARCHIVE_VERSIONS = (144, 157, 159, 164, 166, 216, _DRAWING_ANNOTATIONS_ARCHIVE_VERSION,
                             MANUAL_DETAIL_ARCHIVE, MANUAL_SECTION_ARCHIVE)


def _drawing_archive_version(manifest):
    if any(MANUAL_SECTION_DESTINATION in args for args in _feature_records(manifest, 'drawing_section_view')):
        return MANUAL_SECTION_ARCHIVE
    if any(MANUAL_DETAIL_DESTINATION in args for args in _feature_records(manifest, 'drawing_detail_view')):
        return MANUAL_DETAIL_ARCHIVE
    if (has_component_manifest(manifest, ('drawing_annotations',))
            or any(args.get('axis') == 'oblique' for args in _feature_records(manifest, 'drawing_section_view'))):
        return _DRAWING_ANNOTATIONS_ARCHIVE_VERSION
    if has_component_manifest(manifest, ('drawing_flat_pattern',)):
        return 216
    for key, version in (('center_marks', 166), ('arc', 164), ('circular', 159)):
        if any(key in args for args in _feature_records(manifest, 'drawing_overall_dimensions')):
            return version
    if has_component_manifest(manifest, ('drawing_overall_dimensions',)):
        return 157
    if has_component_manifest(manifest, _DRAWING_VIEWS):
        return 144
    return 0


_GROUND_ARCHIVE_VERSION = 100
_MEAN_CURVATURE_ARCHIVE_VERSION = 111
_ASSEMBLY_ARCHIVE_VERSION = 215
_NESTED_ASSEMBLY_ARCHIVE_VERSION = 217
_MATERIAL_COLOR_ARCHIVE_VERSION = 218
_FACE_IMAGE_ARCHIVE_VERSION = 219
_SOLID_SWEEP_ARCHIVE_VERSION = 220
_FULL_REVOLUTION_ARCHIVE_VERSION = 221
_MODEL_SWEEP_CHAIN_ARCHIVE_VERSION = 222
_RULED_SURFACE_LOFT_ARCHIVE_VERSION = 223
_MERIDIAN_SWEEP_ARCHIVE_VERSION = 224
_RAIL_PREFIX_ARCHIVE_VERSION = 225
_SURFACE_FRACTION_ARCHIVE_VERSION = 226
_ROUND_FACE_EDIT_ARCHIVE_VERSION = 227
_EXACT_FACE_OFFSET_ARCHIVE_VERSION = 228
_MULTI_PLANE_SPLIT_ARCHIVE_VERSION = 229
_ADVANCED_TAP_ARCHIVE_VERSION = 230
_FLAT_SPIRAL_ARCHIVE_VERSION = 231
_LINKED_COIL_ARCHIVE_VERSION = 232
_TRI_CORNER_ARCHIVE_VERSION = 233
_EXTENDED_LOFT_ARCHIVE_VERSION = 234
_SPATIAL_PATTERN_ARCHIVE_VERSION = 235
_REVIEWED_PATTERN_COMPUTE_ARCHIVE_VERSION = 236
_PARALLEL_JOINT_ARCHIVE_VERSION = 237
_PARALLEL_SHEET_ARCHIVE_VERSION = 238
_SERIAL_JOINT_ARCHIVE_VERSION = 239
_ASSEMBLY_POSE_PRESET_ARCHIVE_VERSION = 240
_JOINT_CONTACT_POLICY_ARCHIVE_VERSION = 241
_CYLINDER_CONTACT_ARCHIVE_VERSION = 242
_ROUND_DRAFT_ARCHIVE_VERSION = 243
_MULTI_SHELL_ARCHIVE_VERSION = 244
_GRID_PLANE_ARCHIVE_VERSION = 245
_NAMED_DISPLAY_ARCHIVE_VERSION = 246
_PANE_GRID_ARCHIVE_VERSION = 247
_OPPOSITE_RETURNS_ARCHIVE_VERSION = 248
_INDEPENDENT_CORNER_ARCHIVE_VERSION = 249
_POSITIONED_BENDS_ARCHIVE_VERSION = 250
_OFFSET_FACE_SETS_ARCHIVE_VERSION = 252
_MIXED_SPLIT_ARCHIVE_VERSION = 253
_PROJECTED_FACE_SPLIT_ARCHIVE_VERSION = 254
_REFERENCED_MOVE_ARCHIVE_VERSION = 255
_REFERENCED_SCALE_ARCHIVE_VERSION = 256
_COORDINATED_FACE_ARCHIVE_VERSION = 257
_ROUND_SURFACE_ARCHIVE_VERSION = 259
_TANGENT_RELATIONSHIP_ARCHIVE_VERSION = 260
_LEGACY_SOLID_SWEEP_ARCHIVES = tuple(range(120, 126))
_LEGACY_NESTED_ASSEMBLY_ARCHIVES = (126, 149)


def _uses_tangent_relationship(manifest):
    return has_component_manifest(manifest, ('tangent_slider_relationship',))


from UI.model.surface_body import EXTRUDE_SURFACE_KIND, SPLINE_SURFACE_EXTRUDE_ARCHIVE, spline_surface_extrude_used


from UI.model.surface_extrude_chain import SURFACE_EXTRUDE_CHAIN_ARCHIVE, surface_extrude_chain_record
from UI.model.surface_extrude_extent import (
    SURFACE_EXTRUDE_EXTENT_ARCHIVE, SURFACE_EXTRUDE_OFFSET_ARCHIVE,
    get_surface_extrude_target, surface_extrude_extent_record,
)
from UI.model.surface_extrude_target import (
    EXTRUDE_ANGLED_KINDS, EXTRUDE_RULED_KINDS, EXTRUDE_TO_ANGLED_OBJECT_ARCHIVE, EXTRUDE_TO_OBJECT_ARCHIVE,
    EXTRUDE_SOLID_KINDS, EXTRUDE_TO_RULED_TARGET_ARCHIVE, EXTRUDE_TO_SOLID_TARGET_ARCHIVE,
)


def _uses_offset_surface_extrude(manifest):
    return any((extent := surface_extrude_extent_record(args)) is not None and extent['mode'] == 'offset_start'
               for args in _feature_records(manifest, EXTRUDE_SURFACE_KIND))


def _uses_solid_face_surface_extrude(manifest):
    return any((target := get_surface_extrude_target(args)) is not None and target['kind'] in EXTRUDE_SOLID_KINDS
               for args in _feature_records(manifest, EXTRUDE_SURFACE_KIND))


def _uses_ruled_surface_extrude(manifest):
    return any((target := get_surface_extrude_target(args)) is not None and target['kind'] in EXTRUDE_RULED_KINDS
               for args in _feature_records(manifest, EXTRUDE_SURFACE_KIND))


def _uses_angled_surface_extrude(manifest):
    return any((target := get_surface_extrude_target(args)) is not None and target['kind'] in EXTRUDE_ANGLED_KINDS
               for args in _feature_records(manifest, EXTRUDE_SURFACE_KIND))


def _uses_object_surface_extrude(manifest):
    return any(get_surface_extrude_target(args) is not None
               for args in _feature_records(manifest, EXTRUDE_SURFACE_KIND))


def _uses_surface_extrude_extent(manifest):
    used = False
    for args in _feature_records(manifest, EXTRUDE_SURFACE_KIND):
        used |= bool(surface_extrude_extent_record(args))
    return used


def _uses_surface_extrude_chain(manifest):
    used = False
    for args in _feature_records(manifest,EXTRUDE_SURFACE_KIND):
        used |= bool(surface_extrude_chain_record(args))
    return used


def _uses_spline_surface_extrude(manifest):
    used = False
    for args in _feature_records(manifest,EXTRUDE_SURFACE_KIND):
        used |= spline_surface_extrude_used(args)
    return used


def _uses_round_surface(manifest):
    from UI.model.surface_body import ROUND_THICKEN_KIND, SPHERE_OFFSET_KIND

    return has_component_manifest(manifest, (ROUND_THICKEN_KIND, SPHERE_OFFSET_KIND))


def _uses_toroidal_surface(manifest):
    from UI.model.surface_body import TORUS_EXTEND_KIND, TORUS_OFFSET_KIND, TORUS_SECTOR_KIND, TORUS_THICKEN_KIND

    from UI.model.split_body_mixed import MIXED_BODY_SPLIT

    if has_component_manifest(manifest, (TORUS_EXTEND_KIND, TORUS_OFFSET_KIND, TORUS_SECTOR_KIND, TORUS_THICKEN_KIND)):
        return True
    for args in _feature_records(manifest, 'split_body'):
        if TOROIDAL_SPLIT_TOOL in args:
            return True
        mixed = args.get(MIXED_BODY_SPLIT)
        marks = mixed.get('marks') if isinstance(mixed, dict) else None
        if isinstance(marks, list) and any(isinstance(mark, dict) and mark.get('kind') == 'torus' for mark in marks):
            return True
    return False


from UI.model.unified_internal_classes import (
    UNIFIED_BORE_THREAD_ARCHIVE, UNIFIED_INTERNAL_CLASS_ARCHIVE,
    uses_unified_bore_thread_class, uses_unified_internal_class,
)
from UI.model.unified_external_classes import UNIFIED_EXTERNAL_CLASS_ARCHIVE, uses_unified_external_class
from UI.model.modeled_unified_class import MODELED_UNIFIED_CLASS_ARCHIVE, MODELED_UNIFIED_CLASS
from UI.model.thread_classes import THREAD_CLASS_ARCHIVE, validate_class_recipe
from UI.model.unified_numbered_classes import NUMBERED_CLASS_ARCHIVE, uses_numbered_unified_class


def _uses_thread_class_profile(manifest):
    used = False
    for kind in ('thread', 'hole'):
        for args in _feature_records(manifest, kind):
            used |= validate_class_recipe(args, hole=kind == 'hole') is not None
    return used


def _uses_modeled_unified_class(manifest):
    return any(MODELED_UNIFIED_CLASS in args for args in _feature_records(manifest, 'thread'))


def _uses_unified_internal_class(manifest):
    return any(uses_unified_internal_class(args) for args in _feature_records(manifest, 'hole'))


def _uses_unified_bore_thread_class(manifest):
    return any(uses_unified_bore_thread_class(args) for args in _feature_records(manifest, 'thread'))


def _uses_unified_external_class(manifest):
    return any(uses_unified_external_class(args) for args in _feature_records(manifest, 'thread'))


def _uses_numbered_unified_class(manifest):
    return (any(uses_numbered_unified_class(args, hole=True) for args in _feature_records(manifest, 'hole'))
            or any(uses_numbered_unified_class(args) for args in _feature_records(manifest, 'thread')))


def _uses_advanced_tap(manifest):
    from UI.model.tapped_hole import TAP_SPAN

    return any('tap_standard' in args or TAP_SPAN in args or ('taper_tap' in args and args.get('left') is True)
               for args in _feature_records(manifest, 'hole'))


def _uses_flat_spiral(manifest):
    from UI.model.flat_spiral import SPIRAL_MODE

    return any(args.get('coil_mode') == SPIRAL_MODE for args in _feature_records(manifest, 'coil'))


def _uses_linked_coil(manifest):
    from UI.model.coil_reference import COIL_PHASE, COIL_REFERENCE_DIAMETER, MODEL_COIL_AXIS

    return any(COIL_PHASE in args or COIL_REFERENCE_DIAMETER in args
               or (isinstance(axis := args.get('coil_axis'), dict) and axis.get('kind') == MODEL_COIL_AXIS)
               for args in _feature_records(manifest, 'coil'))


def _uses_reviewed_pattern_compute(manifest):
    from UI.model.body_pattern import CLOSED_BODY_PATH, MODEL_BODY_PATH, PLANAR_BODY_PATH
    from UI.model.ordered_feature_pattern import ADJUST_STRATEGY, ORDERED_FIELD

    from UI.model.native_face_pattern import FACE_PATH_START, FACE_PATH_SYMMETRIC

    if any({CLOSED_BODY_PATH, MODEL_BODY_PATH, PLANAR_BODY_PATH, FACE_PATH_START, FACE_PATH_SYMMETRIC}.intersection(args)
           for args in _feature_records(manifest, 'face_pattern')):
        return True
    for args in _feature_records(manifest, 'feature_pattern'):
        spec = args.get(ORDERED_FIELD)
        if isinstance(spec, dict) and (spec.get('mode') == 'optimized' or ADJUST_STRATEGY in spec
                or isinstance(placement := spec.get('placement'), dict)
                and {CLOSED_BODY_PATH, MODEL_BODY_PATH, PLANAR_BODY_PATH}.intersection(placement)):
            return True
    return False


def _uses_spatial_component_pattern(manifest):
    from UI.model.body_pattern import CLOSED_BODY_PATH, MODEL_BODY_PATH, PLANAR_BODY_PATH
    from UI.model.component_spatial_pattern import SPATIAL_PATTERN

    return (any(SPATIAL_PATTERN in args for args in _feature_records(manifest, LINKED_KIND))
            or any({CLOSED_BODY_PATH, MODEL_BODY_PATH, PLANAR_BODY_PATH}.intersection(args)
                   for kind in ('path_pattern', 'path_direction_pattern') for args in _feature_records(manifest, kind)))


def _uses_native_open_loft_bores(manifest):
    return any(args.get('closed', False) is False and native_loft_bores_used(args)
               for args in _feature_records(manifest, 'loft'))


def _uses_native_loft_bores(manifest):
    return any(native_loft_bores_used(args) for args in _feature_records(manifest, 'loft'))


def _uses_elliptical_polygon_combined(manifest):
    for args in _feature_records(manifest, 'loft'):
        options = elliptical_polygon_options(args)
        if options is not None and {'correspondence', 'moving_bores'} <= options.keys():
            return True
    return False


def _uses_elliptical_polygon_bores(manifest):
    return any('moving_bores' in (elliptical_polygon_options(args) or {})
               for args in _feature_records(manifest, 'loft'))


def _uses_elliptical_polygon_correspondence(manifest):
    return any('correspondence' in (elliptical_polygon_options(args) or {})
               for args in _feature_records(manifest, 'loft'))


def _uses_elliptical_polygon_ring(manifest):
    return any(elliptical_polygon_options(args) is not None for args in _feature_records(manifest, 'loft'))


def _uses_closed_polygon_multi_bore(manifest):
    return any(closed_polygon_multi_bore_used(args) for args in _feature_records(manifest, 'loft'))


def _uses_closed_polygon_resample(manifest):
    return any(closed_polygon_resample_used(args) for args in _feature_records(manifest, 'loft'))


def _uses_closed_polygon_corners(manifest):
    return any(closed_polygon_corners_used(args) for args in _feature_records(manifest, 'loft'))


def _uses_closed_polygon_bore(manifest):
    return any(closed_polygon_bore_used(args) for args in _feature_records(manifest, 'loft'))


def _uses_closed_polygon_ring(manifest):
    return any(closed_polygon_ring_used(args) for args in _feature_records(manifest, 'loft'))


def _uses_extended_loft(manifest):
    from UI.model.closed_rotating_ellipse_loft import ROTATING_ELLIPSE_RING
    from UI.model.rectangular_loft_direction import RECTANGLE_DIRECTION
    from UI.model.axial_point_loft import AXIAL_POINT_TIPS
    from UI.model.closed_rectangular_loft import RECTANGULAR_RING
    from UI.model.loft_model_guides import MODEL_GUIDES

    keys = {MODEL_GUIDES, RECTANGULAR_RING, ROTATING_ELLIPSE_RING, AXIAL_POINT_TIPS, RECTANGLE_DIRECTION}
    return any(keys.intersection(args) for args in _feature_records(manifest, 'loft'))


def _uses_trihedral_corner(manifest):
    from UI.model.trihedral_corner import CHAMFER_BLEND, CORNER_SPAN, SETBACK_FILLET

    return any(args.get('corner_type') == mode or CORNER_SPAN in args
               for kind, mode in (('fillet', SETBACK_FILLET), ('chamfer', CHAMFER_BLEND))
               for args in _feature_records(manifest, kind))


def _uses_referenced_scale(manifest):
    from UI.model.referenced_scale import REFERENCED_SCALE

    return any(REFERENCED_SCALE in args for args in _feature_records(manifest, 'scale'))


def _uses_referenced_move(manifest):
    from UI.model.referenced_move import REFERENCED_MOVE

    return any(REFERENCED_MOVE in args for args in _feature_records(manifest, 'move'))


def _uses_projected_face_split(manifest):
    from UI.model.split_face_projected_edges import EXACT_SPLIT_PROJECTION

    return any(EXACT_SPLIT_PROJECTION in args or 'split_reverse_vector' in args
               for args in _feature_records(manifest, 'split_face'))


def _uses_extended_round_split(manifest):
    return any(EXTENDED_ROUND_SPLIT in args for args in _feature_records(manifest, 'split_face'))


def _uses_clipped_planar_split(manifest):
    return any(CLIP_PLANAR_SPLIT in args for args in _feature_records(manifest, 'split_face'))


def _uses_mixed_batch_split(manifest):
    return any(mixed_batch_used(args) for args in _feature_records(manifest, 'split_body'))


def _uses_split_face_groups(manifest):
    return any(SPLIT_FACE_GROUPS in args for args in _feature_records(manifest, 'split_face'))


def _uses_clipped_axial_split(manifest):
    for args in _feature_records(manifest, 'split_face'):
        if CLIP_AXIAL_SPLIT in args:
            return True
        groups = args.get(SPLIT_FACE_GROUPS)
        if isinstance(groups, list) and any(isinstance(row, dict) and CLIP_AXIAL_SPLIT in row for row in groups):
            return True
    return False


def _uses_native_curved_move(manifest):
    return any(NATIVE_THROUGH_CURVED_MOVE in args for args in _feature_records(manifest, 'move_planar_faces'))


def _uses_native_through_rotation(manifest):
    return any(NATIVE_THROUGH_ROTATION in args for args in _feature_records(manifest, 'move_planar_faces'))


def _uses_native_through_groups(manifest):
    return any(MOVE_NATIVE_THROUGH_GROUPS in args for args in _feature_records(manifest, 'move_planar_faces'))


def _uses_native_through_move(manifest):
    return any(MOVE_NATIVE_THROUGH in args for args in _feature_records(manifest, 'move_planar_faces'))


def _uses_curved_through_heal(manifest):
    return any(HEAL_CURVED_THROUGH in args for args in _feature_records(manifest, 'delete_face_heal'))


def _uses_native_through_heal(manifest):
    return any(HEAL_NATIVE_THROUGH in args for args in _feature_records(manifest, 'delete_face_heal'))


def _uses_blind_pocket_heal(manifest):
    return any(HEAL_BLIND_POCKETS in args for args in _feature_records(manifest, 'delete_face_heal'))


def _uses_tilted_cap_replacement(manifest):
    for args in _feature_records(manifest, 'replace_face'):
        rows = args.get('replacement_sets', [args])
        if isinstance(rows, list) and any(isinstance(row, dict) and TILTED_CAP_REPLACEMENT in row for row in rows):
            return True
    return False


def _uses_combine_body_batch(manifest):
    return any(COMBINE_BODY_BATCH in args for args in _feature_records(manifest, 'combine'))


def _uses_combine_body_groups(manifest):
    return any(COMBINE_BODY_GROUPS in args for args in _feature_records(manifest, 'combine'))


def _uses_dual_prismatic_caps(manifest):
    return any(DUAL_CAP_REPLACEMENT in args for args in _feature_records(manifest, 'replace_face'))


def _uses_advanced_seam_heal(manifest):
    return any(HEAL_ADVANCED_PARTITIONS in args for args in _feature_records(manifest, 'delete_face_heal'))


from UI.model.split_face_round_curves import (CLOSEST_ROUND_CURVES_SPLIT, CLOSEST_ROUND_CURVES_SPLIT_VERSION,
                                            MERIDIAN_SPLINE_SPLIT, MERIDIAN_SPLINE_SPLIT_VERSION,
                                            EQUATORIAL_SPLINE_SPLIT, EQUATORIAL_SPLINE_SPLIT_VERSION,
                                            CENTRAL_CONIC_SPHERE_SPLIT, CENTRAL_CONIC_SPHERE_SPLIT_VERSION)


from UI.model.split_face_spherical_conic_trim import TRIMMED_CONIC_SPHERE_SPLIT, TRIMMED_CONIC_SPHERE_SPLIT_VERSION
from UI.model.split_face_projected_edges import PLANAR_NATIVE_CONIC_SPLIT, PLANAR_NATIVE_CONIC_SPLIT_VERSION
from UI.model.native_face_pattern import FACE_MIXED_SEEDS,FACE_MIXED_SEEDS_ARCHIVE
from UI.model.entity_mirror import MIXED_FACE_MIRROR_ARCHIVE


from UI.model.modeled_taper_pipe_thread import MODELED_TAPER_TAP,MODELED_TAPER_TAP_ARCHIVE,MODELED_TAPER_SINK_ARCHIVE

from UI.model.external_component import PRESERVED_EXTERNAL_ARCHIVE,preserved_external_archive_used
from UI.model.replace_round_prism_cap import ROUND_PRISMATIC_CAP,ROUND_PRISMATIC_CAP_ARCHIVE
from UI.model.replace_spline_cap import SPLINE_CAP_REPLACEMENT,SPLINE_CAP_REPLACEMENT_ARCHIVE
from UI.model.replace_round_support import SPHERICAL_BAND_TRANSITION,SPHERICAL_BAND_TRANSITION_ARCHIVE
from UI.model.inline_spatial_geometry import SPATIAL_COORDINATE_LINK_ARCHIVE, SPATIAL_COORDINATE_LINKS
from UI.model.offset_cylindrical_passages import (
    CYLINDRICAL_BORE_CAP_OFFSET, CYLINDRICAL_BORE_CAP_OFFSET_ARCHIVE,
    CYLINDRICAL_PASSAGE_OFFSET, CYLINDRICAL_PASSAGE_OFFSET_ARCHIVE,
)
from UI.model.offset_tapered_passages import (
    TAPERED_PASSAGE_OFFSET, TAPERED_PASSAGE_OFFSET_ARCHIVE, TAPERED_PASSAGE_REPLACEMENT, TAPERED_PASSAGE_REPLACEMENT_ARCHIVE,
    TAPERED_PASSAGE_WALL_OFFSET, TAPERED_PASSAGE_WALL_OFFSET_ARCHIVE,
    TAPERED_PASSAGE_WALL_REPLACEMENT, TAPERED_PASSAGE_WALL_REPLACEMENT_ARCHIVE,
    TAPERED_PASSAGE_STOCK_MOVE, TAPERED_PASSAGE_STOCK_MOVE_ARCHIVE,
)
from UI.model.stepped_round_offsets import (STEPPED_ROUND_PROFILE,STEPPED_ROUND_ARCHIVE,STEPPED_ROUND_REPLACEMENT,STEPPED_ROUND_REPLACEMENT_ARCHIVE)

def _uses_round_prism_cap(manifest):
    for args in _feature_records(manifest,'replace_face'):
        records=args.get('replacement_sets',[args])
        if isinstance(records,list) and any(isinstance(record,dict) and ROUND_PRISMATIC_CAP in record for record in records):
            return True
    return False


def _uses_spline_cap_replacement(manifest):
    for args in _feature_records(manifest,'replace_face'):
        records=args.get('replacement_sets',[args])
        if isinstance(records,list) and any(isinstance(record,dict) and SPLINE_CAP_REPLACEMENT in record for record in records):
            return True
    return False


def _uses_spherical_band_transition(manifest):
    for args in _feature_records(manifest,'replace_face'):
        records=args.get('replacement_sets',[args])
        if isinstance(records,list) and any(isinstance(record,dict) and SPHERICAL_BAND_TRANSITION in record for record in records):
            return True
    return False


def _uses_tapered_passage_stock_move(manifest):
    return any(TAPERED_PASSAGE_STOCK_MOVE in args for args in _feature_records(manifest, 'move_planar_faces'))


def _uses_tapered_passage_wall_replacement(manifest):
    return any(TAPERED_PASSAGE_WALL_REPLACEMENT in args for args in _feature_records(manifest, 'replace_face'))


def _uses_tapered_passage_replacement(manifest):
    return any(TAPERED_PASSAGE_REPLACEMENT in args for args in _feature_records(manifest, 'replace_face'))


def _uses_stepped_round_replacement(manifest):
    return any(STEPPED_ROUND_REPLACEMENT in args for args in _feature_records(manifest,'replace_face'))

def _uses_spatial_coordinate_links(manifest):
    for args in _feature_records(manifest, 'planar_sketch'):
        rows = args.get('inline_spatial_curves')
        if isinstance(rows,list) and any(isinstance(row,dict) and SPATIAL_COORDINATE_LINKS in row for row in rows):
            return True
    return False


def _uses_cylindrical_bore_cap_offset(manifest):
    return any(CYLINDRICAL_BORE_CAP_OFFSET in args for args in _feature_records(manifest, 'press_pull'))


def _uses_cylindrical_passage_offset(manifest):
    return any(CYLINDRICAL_PASSAGE_OFFSET in args for args in _feature_records(manifest, 'press_pull'))


def _uses_tapered_passage_wall_offset(manifest):
    return any(TAPERED_PASSAGE_WALL_OFFSET in args for args in _feature_records(manifest, 'press_pull'))


def _uses_tapered_passage_offset(manifest):
    return any(TAPERED_PASSAGE_OFFSET in args for args in _feature_records(manifest, 'press_pull'))


def _uses_stepped_round_offsets(manifest):
    return any(STEPPED_ROUND_PROFILE in args for args in _feature_records(manifest,'press_pull'))

def _uses_modeled_taper_sink(manifest):
    return any(MODELED_TAPER_TAP in args and args.get('hole_kind')=='countersink'
               for args in _feature_records(manifest,'hole'))


def _uses_modeled_taper_tap(manifest):
    return any(MODELED_TAPER_TAP in args for args in _feature_records(manifest,'hole'))


def _uses_mixed_face_mirror(manifest):
    return any(FACE_MIXED_SEEDS in args for args in _feature_records(manifest,'material_mirror'))


def _uses_mixed_face_pattern(manifest):
    return any(FACE_MIXED_SEEDS in args for args in _feature_records(manifest,'face_pattern'))


def _uses_spline_iso_split(manifest, option=SPLINE_ISO_SPLIT):
    for args in _feature_records(manifest,'split_face'):
        groups=args.get('split_face_groups',[args])
        if isinstance(groups,list) and any(isinstance(row,dict) and option in row for row in groups):
            return True
    return False


def _uses_conic_openings_split(manifest):
    for recipe in _feature_records(manifest, 'split_face'):
        groups = recipe.get('split_face_groups', [recipe])
        if isinstance(groups, list) and any(isinstance(row, dict) and row.get(CONIC_SPLINE_SPLIT) in CONIC_OPENING_SPLIT_CHARTS
                                              for row in groups):
            return True
    return False


def _uses_generated_vector_split(manifest):
    for args in _feature_records(manifest,'split_face'):
        groups=args.get('split_face_groups',[args])
        if isinstance(groups,list) and any(isinstance(row,dict) and (GENERATED_VECTOR_SPLIT in row or GENERATED_CLOSEST_SPLIT in row) for row in groups):
            return True
    return False


def _uses_closest_round_curves_split(manifest, option=CLOSEST_ROUND_CURVES_SPLIT):
    for args in _feature_records(manifest,'split_face'):
        groups=args.get('split_face_groups',[args])
        if isinstance(groups, list) and any(isinstance(row, dict) and option in row for row in groups):
            return True
    return False


def _uses_cone_vector_split(manifest):
    for args in _feature_records(manifest, 'split_face'):
        groups = args.get('split_face_groups',[args])
        if isinstance(groups,list) and any(isinstance(row,dict) and CONE_VECTOR_SPLIT in row for row in groups):
            return True
    return False


def _uses_advanced_solid_offsets(manifest):
    return any(ADVANCED_SOLID_OFFSETS in args for args in _feature_records(manifest, 'press_pull'))


def _uses_split_face_tool_options(manifest):
    for args in _feature_records(manifest, 'split_face'):
        groups = args.get('split_face_groups',[args])
        if not isinstance(groups,list):
            continue
        for row in groups:
            tools = row.get('tools',[row.get('tool')]) if isinstance(row,dict) else ()
            if isinstance(tools,list) and any(isinstance(tool,dict) and BOUNDARY_TOOL_OPTIONS in tool for tool in tools):
                return True
    return False


def _uses_partitioned_blind_mouths(manifest):
    return any(HEAL_PARTITIONED_MOUTHS in args for args in _feature_records(manifest,'delete_face_heal'))


def _uses_curved_blind_mouths(manifest):
    return any(HEAL_CURVED_MOUTHS in args for args in _feature_records(manifest, 'delete_face_heal'))


def _uses_boundary_action_groups(manifest):
    return any(BOUNDARY_FILL_GROUPS in args for args in _feature_records(manifest, 'boundary_fill'))


def _uses_round_draft_pair(manifest):
    return any(ROUND_PAIR_ANGLES in args for args in _feature_records(manifest, 'draft'))


def _uses_independent_round_shell(manifest):
    return any(ROUND_SHELL_WALLS in args for args in _feature_records(manifest, 'shell'))


def _uses_draft_face_angles(manifest):
    return any(DRAFT_FACE_ANGLES in args for args in _feature_records(manifest, 'draft'))


def _uses_tapered_full_round(manifest):
    return any(tapered_full_round_used(args) for args in _feature_records(manifest, 'fillet'))


def _uses_prismatic_side_wall_mode(manifest):
    return any(PRISMATIC_SIDE_WALLS in args for kind in ('replace_face','move_planar_faces')
               for args in _feature_records(manifest, kind))


def _uses_single_hinged_tool(manifest):
    return any(hinged_single_tool_used(args) for args in _feature_records(manifest, 'split_body'))


def _uses_native_batch_extension(manifest, marker):
    return any(native_batch_extension_used(args, marker) for args in _feature_records(manifest, 'split_body'))


def _uses_native_split_review(manifest):
    return any(native_review_used(args) for args in _feature_records(manifest, 'split_body'))


def _uses_move_curved_blind_groups(manifest):
    return any(MOVE_CURVED_BLIND_GROUPS in args for args in _feature_records(manifest,'move_planar_faces'))


def _uses_move_curved_blind_pockets(manifest):
    return any(MOVE_CURVED_BLIND_POCKETS in args for args in _feature_records(manifest,'move_planar_faces'))


def _uses_move_blind_pocket_groups(manifest):
    return any(MOVE_BLIND_POCKET_GROUPS in args for args in _feature_records(manifest,'move_planar_faces'))


def _uses_move_blind_pockets(manifest):
    return any(MOVE_BLIND_POCKETS in args for args in _feature_records(manifest,'move_planar_faces'))


def _uses_move_opening_groups(manifest):
    return any(MOVE_OPENING_GROUPS in args for args in _feature_records(manifest, 'move_planar_faces'))


def _uses_move_face_groups(manifest):
    return any(MOVE_FACE_GROUPS in args for args in _feature_records(manifest, 'move_planar_faces'))


def _uses_move_axial_caps(manifest):
    return any(MOVE_AXIAL_CAPS in args for args in _feature_records(manifest, 'move_planar_faces'))


def _uses_move_prismatic_ends(manifest):
    return any(MOVE_PRISMATIC_ENDS in args for args in _feature_records(manifest, 'move_planar_faces'))


def _uses_move_round_ends(manifest):
    return any(MOVE_ROUND_ENDS in args for args in _feature_records(manifest, 'move_planar_faces'))


def _uses_move_mixed_ends(manifest):
    return any(MOVE_MIXED_ENDS in args for args in _feature_records(manifest, 'move_planar_faces'))


def _uses_shell_face_walls(manifest):
    for args in _feature_records(manifest, 'shell'):
        rows = args.get('shell_targets')
        if isinstance(rows, list) and any(isinstance(row, dict) and SHELL_FACE_WALLS in row for row in rows):
            return True
    return False


def _uses_boundary_tool_options(manifest):
    for args in _feature_records(manifest, 'boundary_fill'):
        rows = args.get('boundary_tools')
        if isinstance(rows, list) and any(isinstance(row, dict) and BOUNDARY_TOOL_OPTIONS in row for row in rows):
            return True
    return False


def _uses_boundary_analytic_review(manifest):
    return any(BOUNDARY_ANALYTIC_REVIEW in args for args in _feature_records(manifest, 'boundary_fill'))


def _uses_native_edge_split(manifest):
    for args in _feature_records(manifest, 'split_face'):
        tools = args.get('tools', [args['tool']] if 'tool' in args else [])
        if isinstance(tools, list) and any(isinstance(tool, dict) and tool.get('kind') == NATIVE_SPLIT_EDGE for tool in tools):
            return True
    return False


def _uses_mixed_body_split(manifest):
    from UI.model.split_body_mixed import MIXED_BODY_SPLIT

    return any(MIXED_BODY_SPLIT in args for args in _feature_records(manifest, 'split_body'))


def _uses_multi_plane_split(manifest):
    from UI.model.split_body_planes import MULTI_PLANE_SPLIT

    return any(MULTI_PLANE_SPLIT in args for args in _feature_records(manifest, 'split_body'))


def _uses_exact_face_offset(manifest):
    from UI.model.exact_face_offset import EXACT_OFFSET_FLAG

    return any(EXACT_OFFSET_FLAG in args for args in _feature_records(manifest, 'press_pull'))


def _uses_face_offset_sets(manifest):
    from UI.model.offset_face_sets import OFFSET_FACE_SETS

    return any(OFFSET_FACE_SETS in args for args in _feature_records(manifest, 'press_pull'))


def _uses_coordinated_face_edits(manifest):
    from UI.model.coordinated_face_replacement import COORDINATED_REPLACEMENT, HEAL_THROUGH_OPENINGS
    from UI.model.move_prismatic_openings import MOVE_THROUGH_OPENINGS

    return (any(COORDINATED_REPLACEMENT in args for args in _feature_records(manifest, 'replace_face'))
            or any(HEAL_THROUGH_OPENINGS in args for args in _feature_records(manifest, 'delete_face_heal'))
            or any(MOVE_THROUGH_OPENINGS in args for args in _feature_records(manifest, 'move_planar_faces')))


def _uses_round_face_edits(manifest):
    from UI.model.heal_face_partitions import HEAL_PARTITIONS
    from UI.model.prismatic_face_offset import PRISMATIC_REPLACEMENT
    from UI.model.round_surface_support import ANALYTIC_CLOSEST, ANALYTIC_REPLACEMENT, ANALYTIC_SPLIT_TOOL

    for args in _feature_records(manifest, 'replace_face'):
        records = args.get('replacement_sets', [args])
        if isinstance(records, list) and any(isinstance(record, dict) and {ANALYTIC_REPLACEMENT, PRISMATIC_REPLACEMENT} & record.keys()
                                             for record in records):
            return True
    return (any(ANALYTIC_CLOSEST in args for args in _feature_records(manifest, 'split_face'))
            or any(ANALYTIC_SPLIT_TOOL in args for args in _feature_records(manifest, 'split_body'))
            or any(HEAL_PARTITIONS in args for args in _feature_records(manifest, 'delete_face_heal')))


def _uses_ground_display(manifest):
    view = manifest.get('view')
    if not isinstance(view, dict):
        return False
    flags = {'ground_plane', 'ground_shadow', 'ground_reflection'}.intersection(view)
    if any(view[key] is not True for key in flags):
        raise ValueError('Invalid viewport ground plane, shadow or Joint Origins data version.')
    hidden = view.get('hidden_categories', ())
    return bool(flags or isinstance(hidden, list) and 'joint_origin' in hidden)


from UI.model.solid_sweep_rotary_sector import ROTARY_SECTOR, ROTARY_SECTOR_ARCHIVE


def _uses_rotary_solid_sweep(manifest):
    from UI.model.solid_sweep_linear import LINEAR_SOLID_SWEEP, linear_solid_sweep_source

    rows = [args for args in _feature_records(manifest, LINEAR_SOLID_SWEEP) if ROTARY_SECTOR in args]
    for args in rows:
        linear_solid_sweep_source(args)
    return bool(rows)


def _legacy_solid_sweep_version(manifest):
    from UI.model.solid_sweep_linear import (
        ALIGN_AXIS, BALL_TOOL, BOOLEAN, CLOSED_RING, LINEAR_SOLID_SWEEP, PERPENDICULAR_ENDS, SPHERE_PATH_CHAIN,
    )

    versions = (_SOLID_SWEEP_ARCHIVE_VERSION
                if SPHERE_PATH_CHAIN in args or (PERPENDICULAR_ENDS in args and BALL_TOOL not in args)
                else 125 if args.get(PERPENDICULAR_ENDS) is True else 124 if args.get(CLOSED_RING) is True
                else 123 if args.get(BALL_TOOL) is True else 122 if BOOLEAN in args else 121 if ALIGN_AXIS in args else 120
                for args in _feature_records(manifest, LINEAR_SOLID_SWEEP))
    return max(versions, default=0)


from UI.model.surface_revolution import SPLINE_SURFACE_REVOLVE_ARCHIVE, spline_surface_revolve_used


def _uses_spline_surface_revolve(manifest):
    used=False
    for args in _feature_records(manifest,'revolve_surface'):
        used |= spline_surface_revolve_used(args)
    return used


def _uses_full_revolution(manifest):
    authored = [args['full_revolution'] for args in _feature_records(manifest, 'revolve') if 'full_revolution' in args]
    from UI.model.surface_revolution import REVOLUTION_MODE

    surface_authored = any(REVOLUTION_MODE in args for args in _feature_records(manifest, 'revolve_surface'))
    if any(value is not True for value in authored):
        raise ValueError('Invalid Full Revolve archive data.')
    return bool(authored or surface_authored)


def _uses_surface_path_fraction(manifest):
    return any(SURFACE_PATH_FRACTION in args for kind in ('sweep_surface', 'sweep_arc_surface')
               for args in _feature_records(manifest, kind))


def _uses_nested_assembly(manifest):
    from UI.model.component_graph import PARENT_COMPONENT, RIGID_GROUP_KIND
    from UI.model.rigid_joint import FOLLOW_GROUNDED, INCLUDE_CHILDREN

    return (any(PARENT_COMPONENT in args for args in _feature_records(manifest, 'component_create'))
            or has_component_manifest(manifest, ('component_ground_to_parent', 'component_pose_pin'))
            or any({FOLLOW_GROUNDED, INCLUDE_CHILDREN} & args.keys()
                   for args in _feature_records(manifest, RIGID_GROUP_KIND)))

_LEGACY_RELIEF_ARCHIVE_VERSIONS = (99, 106, 112, 113)


def _legacy_relief_archive_version(manifest):
    """Recognize the four former versions of native bend-end reliefs."""
    from UI.model.sheet_bend_relief import RELIEF_KEYS, RELIEF_MODE
    from UI.model.sheet_unfold import UNFOLD_HOLE_KIND, UNFOLD_KIND

    version = 0
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(steps := graph.get('features'), list):
            continue
        relieved, opened = set(), set()
        for step in steps:
            if not isinstance(step, dict) or not isinstance(identity := step.get('id'), str):
                continue
            args = step.get('parameters')
            kind = step.get('kind')
            if kind == 'sheet_edge_flange' and isinstance(args, dict) and RELIEF_KEYS <= args.keys():
                relieved.add(identity)
                version = max(version, 112 if args.get('base_cutouts') is True
                              else 106 if args.get(RELIEF_MODE) == 'rounded' else 99)
            parent = step.get('input_id')
            if not isinstance(parent, str):
                continue
            if kind == UNFOLD_KIND and parent in relieved:
                opened.add(identity)
            elif kind == UNFOLD_HOLE_KIND and parent in opened:
                version = 113
    return version



from UI.model.sheet_corner_relief import ASYMMETRIC_RELIEF_ARCHIVE
from UI.model.sheet_perimeter_relief import PERIMETER_RELIEF, PERIMETER_RELIEF_ARCHIVE

_SHEET_ARCHIVE_VERSIONS = (145, 146, 147, 148, 152, 153, 158, 167, 168, 169, 180, 181, 182, 183, 214,
                           TEARDROP_HEM_ARCHIVE, CLOSED_HEM_ARCHIVE, ASYMMETRIC_RELIEF_ARCHIVE, PERIMETER_RELIEF_ARCHIVE,
                           RULE_BEND_RELIEF_ARCHIVE)


def _sheet_archive_version(manifest):
    from UI.model.sheet_bend_relief import RELIEF_KEYS, RELIEF_MODE
    from UI.model.sheet_corner_relief import (CORNER_BASE_CUTOUTS, CORNER_RELIEF_PROFILE, CORNER_Y_LENGTH,
                                              CORNER_Y_SETBACK)
    from UI.model.sheet_edge_flange import FLANGE_HEIGHT_DATUM, FLANGE_PROJECTED_HEIGHT, FLANGE_TARGET_PLANE, TEARDROP_HEM, CLOSED_HEM
    from UI.model.sheet_unfold import FOLD_HISTORY_KINDS, UNFOLD_HOLE_KIND

    required = 0
    for kind in FOLD_HISTORY_KINDS:
        for args in _feature_records(manifest, kind):
            required = max(required, 158 if kind == UNFOLD_HOLE_KIND and {'slot_length', 'slot_width'} & args.keys()
                           else 145)
    for args in _feature_records(manifest, 'sheet_edge_flange'):
        relieved = bool((RELIEF_KEYS | {RELIEF_MODE}) & args.keys())
        required = max(required, CLOSED_HEM_ARCHIVE if CLOSED_HEM in args
                       else TEARDROP_HEM_ARCHIVE if TEARDROP_HEM in args
                       else 181 if FLANGE_PROJECTED_HEIGHT in args and relieved
                       else 180 if FLANGE_PROJECTED_HEIGHT in args
                       else 153 if FLANGE_HEIGHT_DATUM in args
                       else 152 if FLANGE_TARGET_PLANE in args
                       else 148 if args.get('open_hem') is True
                       else 147 if args.get('base_cutouts') is True
                       else 146 if relieved else 0)
    for args in _feature_records(manifest, 'sheet_base_flange'):
        if isinstance(rule:=args.get('rule'),dict):
            if {'bend_radius','k_factor'}&rule.keys():
                required=max(required,167)
            if RULE_BEND_RELIEF in rule:
                required=max(required,RULE_BEND_RELIEF_ARCHIVE)
    if any(_feature_records(manifest, 'sheet_line_bend')):
        required = max(required, 168)
    for args in _feature_records(manifest, 'sheet_corner_relief'):
        required = max(required, PERIMETER_RELIEF_ARCHIVE if PERIMETER_RELIEF in args
                       else ASYMMETRIC_RELIEF_ARCHIVE if CORNER_Y_SETBACK in args
                       else 214 if CORNER_Y_LENGTH in args or args.get(CORNER_RELIEF_PROFILE) == 'triangle'
                       else 183 if CORNER_BASE_CUTOUTS in args else 182 if CORNER_RELIEF_PROFILE in args else 169)
    return required


from UI.model.spatial_coons_patch import (
    COONS_SPATIAL_BOUNDARY, COONS_PATCH_ARCHIVE, HIGH_ORDER_COONS_BOUNDARY, HIGH_ORDER_COONS_ARCHIVE,
)

from UI.model.parametric_surface_extension import (
    MULTI_SURFACE_EXTENSION, MULTI_SURFACE_EXTENSION_ARCHIVE, PRESERVE_SPLINE_RANGE_HOLES, PRESERVE_SPLINE_RANGE_HOLES_ARCHIVE,
)
from UI.model.native_untrim import NATIVE_MULTI_UNTRIM,NATIVE_MULTI_UNTRIM_ARCHIVE
from UI.model.restore_spline_domain import RESTORE_NATIVE_SPLINE_DOMAIN,RESTORE_NATIVE_SPLINE_ARCHIVE
from UI.model.polygonal_spline_thicken import (
    POLYGON_SPLINE_THICKEN_ARCHIVE,POLYGON_SPLINE_THICKEN_KIND,
    PRESERVE_POLYGON_THICKEN_ARCHIVE,PRESERVE_POLYGON_THICKEN_HOLES,
)
from UI.model.split_projected_spline import (
    MULTI_PROJECTED_SPLINE_SPLIT_ARCHIVE, SPLIT_PROJECTED_SPLINE_ARCHIVE, SPLIT_PROJECTED_SPLINE_INNER,
    SPLIT_PROJECTED_SPLINE_KIND, SPLIT_REGION_REFERENCE,
)
from UI.model.restore_projected_spline_trim import RESTORE_PROJECTED_SPLINE, RESTORE_PROJECTED_SPLINE_ARCHIVE
from UI.model.trim_polynomial_spline_concave import (
    CONCAVE_SPLINE_TRIM_ARCHIVE, CONCAVE_SPLINE_TRIM_KIND, PRESERVE_CONCAVE_TRIM_ARCHIVE,
)
from UI.model.trim_polynomial_spline_conic import (
    CONIC_SPLINE_TRIM_ARCHIVE, CONIC_SPLINE_TRIM_KIND, MIXED_SPLINE_TRIM_ARCHIVE, PRESERVE_CONIC_TRIM_ARCHIVE,
)
from UI.model.trim_polynomial_spline_polygon import (
    MULTI_POLYGON_TRIM_ARCHIVE, PRESERVE_SPLINE_TRIM_HOLES, PRESERVE_SPLINE_TRIM_HOLES_ARCHIVE,
    TRIM_POLYNOMIAL_POLYGON_ARCHIVE, TRIM_POLYNOMIAL_POLYGON_KIND,
)
from UI.model.bezier_polygon_continuation import (
    BEZIER_POLYGON_CONTINUE_ARCHIVE,BEZIER_POLYGON_CONTINUE_KIND,BSPLINE_POLYGON_CONTINUE,BSPLINE_POLYGON_CONTINUE_ARCHIVE,
)
from UI.model.polygonal_spline_offset import (
    POLYGON_SPLINE_OFFSET_ARCHIVE,POLYGON_SPLINE_OFFSET_KIND,PRESERVE_POLYGON_OFFSET_ARCHIVE,PRESERVE_POLYGON_OFFSET_HOLES,
)
from UI.model.polygonal_spline_range import (
    POLYGON_SPLINE_SIDE_ARCHIVE,POLYGON_SPLINE_SIDE_KIND,PRESERVE_POLYGON_SPLINE_ARCHIVE,PRESERVE_POLYGON_SPLINE_HOLES,
    POLYGON_SPLINE_MULTI_SIDE_ARCHIVE,
)
from UI.model.restore_polygonal_spline_domain import (
    RESTORE_HOLED_POLYGONAL_ARCHIVE,RESTORE_HOLED_POLYGONAL_DOMAIN,
    RESTORE_POLYGONAL_SPLINE_ARCHIVE,RESTORE_POLYGONAL_SPLINE_DOMAIN,
)
from UI.model.hinged_surface_extension import HINGED_SURFACE_ARCHIVE
from UI.model.extract_generated_span import EXTRACT_GENERATED_SPAN_ARCHIVE, extract_span_id
from UI.model.axial_surface_wall import AXIAL_WALL_ARCHIVE, AXIAL_WALL_KIND, axial_wall_settings
from UI.model.axial_open_wall import OPEN_AXIAL_WALL_ARCHIVE, OPEN_AXIAL_WALL_MODE
from UI.model.axial_concave_wall import CONCAVE_AXIAL_WALL_ARCHIVE, CONCAVE_AXIAL_WALL_MODE
from UI.model.axial_wall_boolean import AXIAL_WALL_BOOLEAN_ARCHIVE, axial_wall_operation
from UI.model.axial_surface_range import AXIAL_SURFACE_RANGE_ARCHIVE, AXIAL_SURFACE_RANGE_KIND, axial_range_record
from UI.model.axial_surface_offset import AXIAL_SURFACE_OFFSET_ARCHIVE, AXIAL_SURFACE_OFFSET_KIND, axial_offset_record
from UI.model.planar_spline_patch import PLANAR_SPLINE_BOUNDARY, PLANAR_SPLINE_PATCH_ARCHIVE
from UI.model.planar_patch_loops import PLANAR_PATCH_LOOPS, PLANAR_PATCH_LOOPS_ARCHIVE
from UI.model.triangular_patch_rail import (
    TRIANGULAR_RAIL_ARCHIVE, TRIANGULAR_RAIL_CONSTRAINT, TRIANGULAR_RAIL_POINTS_ARCHIVE,
    TRIANGULAR_RAIL_FAMILY, TRIANGULAR_RAIL_FAMILY_ARCHIVE,
)
from UI.model.triangular_patch import (
    TRIANGULAR_PATCH_ARCHIVE, TRIANGULAR_PATCH_BOUNDARY, TRIANGULAR_POINT_ARCHIVE, TRIANGULAR_POINT_CONSTRAINTS,
)
from UI.model.heal_native_through import (
    HEAL_NATIVE_THROUGH, HEAL_NATIVE_THROUGH_ARCHIVE, HEAL_CURVED_THROUGH, HEAL_CURVED_THROUGH_ARCHIVE,
)
from UI.model.move_native_through import (
    MOVE_NATIVE_THROUGH, MOVE_NATIVE_THROUGH_ARCHIVE, MOVE_NATIVE_THROUGH_GROUPS, MOVE_NATIVE_THROUGH_GROUPS_ARCHIVE,
    NATIVE_THROUGH_ROTATION, NATIVE_THROUGH_ROTATION_ARCHIVE,
    NATIVE_THROUGH_CURVED_MOVE, NATIVE_THROUGH_CURVED_MOVE_ARCHIVE,
)
from UI.model.revolve_surface_limit import (
    REVOLVE_SURFACE_LIMIT_ARCHIVE, revolve_surface_limit_used, REVOLVE_SHELL_LIMIT_ARCHIVE, revolve_shell_limit_used,
    REVOLVE_PAIRED_LIMIT_ARCHIVE, paired_revolve_limits_used,
)
from UI.model.reinforcement_directional_limit import DIRECTIONAL_PRISM_STOP_ARCHIVE,directional_prism_used
from UI.model.reinforcement_round_limit import (ROUND_RIB_STOP_ARCHIVE,round_rib_used,CONVEX_RIB_WEB_STOP_ARCHIVE,convex_reinforcement_used)

_SURFACE_ARCHIVE_VERSIONS = (141, 142, 161, 187, 188, 189, 190, 191, 195, 196, 197, 198, 199, 200,
                             202, 203, 208, 209, 210, 212, 213, TRIM_EXTRUSION_ROUND_SLOT_ARCHIVE, MANIFOLD_STITCH_ARCHIVE_VERSION,
                             PARAMETRIC_SURFACE_EXTEND_VERSION, MULTI_SURFACE_EXTENSION_ARCHIVE, HINGED_SURFACE_ARCHIVE, GENERATED_SURFACE_RANGE_ARCHIVE, FREEFORM_OFFSET_ARCHIVE, FREEFORM_THICKEN_ARCHIVE, COONS_PATCH_ARCHIVE, REVOLVE_SURFACE_LIMIT_ARCHIVE, REVOLVE_SHELL_LIMIT_ARCHIVE, REVOLVE_PAIRED_LIMIT_ARCHIVE, RESTORE_NATIVE_SPLINE_ARCHIVE, PRESERVE_SPLINE_RANGE_HOLES_ARCHIVE, NATIVE_MULTI_UNTRIM_ARCHIVE, ROUND_RIB_STOP_ARCHIVE, CONVEX_RIB_WEB_STOP_ARCHIVE,DIRECTIONAL_PRISM_STOP_ARCHIVE, EXTRACT_GENERATED_SPAN_ARCHIVE, AXIAL_WALL_ARCHIVE, OPEN_AXIAL_WALL_ARCHIVE, AXIAL_SURFACE_RANGE_ARCHIVE, CONCAVE_AXIAL_WALL_ARCHIVE, AXIAL_WALL_BOOLEAN_ARCHIVE, AXIAL_SURFACE_OFFSET_ARCHIVE, PLANAR_SPLINE_PATCH_ARCHIVE, PLANAR_PATCH_LOOPS_ARCHIVE, HIGH_ORDER_COONS_ARCHIVE, TRIANGULAR_PATCH_ARCHIVE, TRIANGULAR_POINT_ARCHIVE, TRIANGULAR_RAIL_ARCHIVE, TRIANGULAR_RAIL_POINTS_ARCHIVE, TRIANGULAR_RAIL_FAMILY_ARCHIVE, RESTORE_POLYGONAL_SPLINE_ARCHIVE, RESTORE_HOLED_POLYGONAL_ARCHIVE, POLYGON_SPLINE_SIDE_ARCHIVE, PRESERVE_POLYGON_SPLINE_ARCHIVE, POLYGON_SPLINE_MULTI_SIDE_ARCHIVE, POLYGON_SPLINE_OFFSET_ARCHIVE, PRESERVE_POLYGON_OFFSET_ARCHIVE, POLYGON_SPLINE_THICKEN_ARCHIVE, PRESERVE_POLYGON_THICKEN_ARCHIVE, BEZIER_POLYGON_CONTINUE_ARCHIVE, BSPLINE_POLYGON_CONTINUE_ARCHIVE, CAVITY_STITCH_ARCHIVE, INDEPENDENT_STITCH_ARCHIVE, TRIM_POLYNOMIAL_POLYGON_ARCHIVE, MULTI_POLYGON_TRIM_ARCHIVE, PRESERVE_SPLINE_TRIM_HOLES_ARCHIVE, CONIC_SPLINE_TRIM_ARCHIVE, MIXED_SPLINE_TRIM_ARCHIVE, PRESERVE_CONIC_TRIM_ARCHIVE, RESTORE_PROJECTED_SPLINE_ARCHIVE, CONCAVE_SPLINE_TRIM_ARCHIVE, PRESERVE_CONCAVE_TRIM_ARCHIVE, SPLIT_PROJECTED_SPLINE_ARCHIVE, MULTI_PROJECTED_SPLINE_SPLIT_ARCHIVE)


def _surface_archive_version(manifest):
    from UI.model.cylindrical_surface_extend import CYLINDER_SECTOR_EXTEND
    from UI.model.cylindrical_surface_thicken import CYLINDRICAL_SECTOR_THICKEN, CYLINDRICAL_THICKEN_KINDS
    from UI.model.native_untrim import NATIVE_UNTRIM
    from UI.model.selective_untrim import SELECTIVE_UNTRIM
    from UI.model.surface_body import (ANALYTIC_PATCH_BOUNDARY, BOUNDARY_PATCH_KIND, CONE_EXTEND_KIND,
                                       CYLINDER_EXTEND_KIND, EXTEND_HINGED_SURFACE_KIND, EXTRACT_SOLID_FACE_KIND, EXTRACT_GENERATED_SPAN_KIND, SOLID_TRIM_SURFACE_KIND,
                                       SPATIAL_PATCH_BOUNDARY, SPHERE_EXTEND_KIND, UNSTITCH_SURFACE_KIND, UNTRIM_KIND)

    introduced = (
        (141, ('stitch_closed_solid',), lambda args: args.get('mode') == 'convex_planar'),
        (142, ('stitch_closed_solid',), lambda args: args.get('mode') == 'capped_rotational'),
        (161, ('offset_conical_surface',), None),
        (187, (BOUNDARY_PATCH_KIND,), lambda args: ANALYTIC_PATCH_BOUNDARY in args),
        (188, (BOUNDARY_PATCH_KIND,), lambda args: SPATIAL_PATCH_BOUNDARY in args),
        (PLANAR_SPLINE_PATCH_ARCHIVE, (BOUNDARY_PATCH_KIND,), lambda args: PLANAR_SPLINE_BOUNDARY in args),
        (PLANAR_PATCH_LOOPS_ARCHIVE, (BOUNDARY_PATCH_KIND,), lambda args: PLANAR_PATCH_LOOPS in args),
        (COONS_PATCH_ARCHIVE,(BOUNDARY_PATCH_KIND,),lambda args: COONS_SPATIAL_BOUNDARY in args),
        (HIGH_ORDER_COONS_ARCHIVE, (BOUNDARY_PATCH_KIND,), lambda args: HIGH_ORDER_COONS_BOUNDARY in args),
        (TRIANGULAR_PATCH_ARCHIVE, (BOUNDARY_PATCH_KIND,), lambda args: TRIANGULAR_PATCH_BOUNDARY in args),
        (TRIANGULAR_POINT_ARCHIVE, (POINT_PATCH_KIND, TWO_POINT_PATCH_KIND),
         lambda args: TRIANGULAR_POINT_CONSTRAINTS in args),
        (TRIANGULAR_RAIL_ARCHIVE, ('patch_rectangular_bezier_rail',), lambda args: TRIANGULAR_RAIL_CONSTRAINT in args),
        (TRIANGULAR_RAIL_POINTS_ARCHIVE, ('patch_rectangular_bezier_rail',),
         lambda args: TRIANGULAR_RAIL_CONSTRAINT in args and RAIL_POINTS in args),
        (TRIANGULAR_RAIL_FAMILY_ARCHIVE, ('patch_rectangular_bezier_rail',),
         lambda args: TRIANGULAR_RAIL_FAMILY in args),
        (REVOLVE_SURFACE_LIMIT_ARCHIVE,('revolve',),revolve_surface_limit_used),
        (REVOLVE_SHELL_LIMIT_ARCHIVE,('revolve',),revolve_shell_limit_used),
        (REVOLVE_PAIRED_LIMIT_ARCHIVE, ('revolve',), paired_revolve_limits_used),
        (RESTORE_NATIVE_SPLINE_ARCHIVE,(RESTORE_OUTER_TRIM_KIND,),lambda args: RESTORE_NATIVE_SPLINE_DOMAIN in args),
        (RESTORE_POLYGONAL_SPLINE_ARCHIVE,(RESTORE_OUTER_TRIM_KIND,),lambda args: RESTORE_POLYGONAL_SPLINE_DOMAIN in args),
        (RESTORE_HOLED_POLYGONAL_ARCHIVE,(RESTORE_OUTER_TRIM_KIND,),lambda args: RESTORE_HOLED_POLYGONAL_DOMAIN in args),
        (RESTORE_PROJECTED_SPLINE_ARCHIVE, (RESTORE_OUTER_TRIM_KIND,), lambda args: RESTORE_PROJECTED_SPLINE in args),
        (POLYGON_SPLINE_SIDE_ARCHIVE,(POLYGON_SPLINE_SIDE_KIND,),None),
        (PRESERVE_POLYGON_SPLINE_ARCHIVE,(POLYGON_SPLINE_SIDE_KIND,),lambda args: PRESERVE_POLYGON_SPLINE_HOLES in args),
        (POLYGON_SPLINE_MULTI_SIDE_ARCHIVE,(POLYGON_SPLINE_SIDE_KIND,),lambda args:'sides' in args),
        (POLYGON_SPLINE_OFFSET_ARCHIVE,(POLYGON_SPLINE_OFFSET_KIND,),None),
        (PRESERVE_POLYGON_OFFSET_ARCHIVE,(POLYGON_SPLINE_OFFSET_KIND,),lambda args:PRESERVE_POLYGON_OFFSET_HOLES in args),
        (POLYGON_SPLINE_THICKEN_ARCHIVE,(POLYGON_SPLINE_THICKEN_KIND,),None),
        (PRESERVE_POLYGON_THICKEN_ARCHIVE,(POLYGON_SPLINE_THICKEN_KIND,),lambda args:PRESERVE_POLYGON_THICKEN_HOLES in args),
        (BEZIER_POLYGON_CONTINUE_ARCHIVE,(BEZIER_POLYGON_CONTINUE_KIND,),None),
        (BSPLINE_POLYGON_CONTINUE_ARCHIVE,(BEZIER_POLYGON_CONTINUE_KIND,),lambda args:BSPLINE_POLYGON_CONTINUE in args),
        (ROUND_RIB_STOP_ARCHIVE,('rib',),round_rib_used),
        (CONVEX_RIB_WEB_STOP_ARCHIVE,('rib','web'),convex_reinforcement_used),
        (DIRECTIONAL_PRISM_STOP_ARCHIVE,('rib','web'),directional_prism_used),
        (189, CYLINDRICAL_THICKEN_KINDS, lambda args: CYLINDRICAL_SECTOR_THICKEN in args),
        (190, (CYLINDER_EXTEND_KIND,), lambda args: CYLINDER_SECTOR_EXTEND in args),
        (191, (UNTRIM_KIND,), lambda args: args.get('remove') == SELECTIVE_UNTRIM),
        (195, ('surface_body_pattern',), None),
        (196, ('surface_body_pattern',), lambda args: 'axis' in args),
        (197, ('surface_body_pattern',), lambda args: 'path' in args),
        (198, ('surface_body_pattern',), lambda args: 'closed' in args),
        (199, ('surface_body_pattern',), lambda args: 'model_path' in args),
        (200, ('surface_body_mirror',), None),
        (202, ('surface_body_pattern',), lambda args: 'shell_copy' in args),
        (203, (CONE_EXTEND_KIND,), None),
        (208, (UNSTITCH_SURFACE_KIND,), lambda args: 'shell_mode' in args),
        (209, (EXTRACT_SOLID_FACE_KIND,), None),
        (EXTRACT_GENERATED_SPAN_ARCHIVE, (EXTRACT_GENERATED_SPAN_KIND,), extract_span_id),
        (AXIAL_SURFACE_RANGE_ARCHIVE, (AXIAL_SURFACE_RANGE_KIND,), axial_range_record),
        (AXIAL_SURFACE_OFFSET_ARCHIVE, (AXIAL_SURFACE_OFFSET_KIND,), lambda args: axial_offset_record(args) is not None),
        (AXIAL_WALL_ARCHIVE, (AXIAL_WALL_KIND,), axial_wall_settings),
        (OPEN_AXIAL_WALL_ARCHIVE, (AXIAL_WALL_KIND,), lambda args: args.get('section') == OPEN_AXIAL_WALL_MODE),
        (CONCAVE_AXIAL_WALL_ARCHIVE, (AXIAL_WALL_KIND,), lambda args: args.get('section') == CONCAVE_AXIAL_WALL_MODE),
        (AXIAL_WALL_BOOLEAN_ARCHIVE, (AXIAL_WALL_KIND,), lambda args: axial_wall_operation(args)[1] is not None),
        (210, (SPHERE_EXTEND_KIND,), None),
        (212, (SOLID_TRIM_SURFACE_KIND,), None),
        (TRIM_EXTRUSION_ROUND_SLOT_ARCHIVE, (TRIM_EXTRUSION_ROUND_SLOT_KIND,), None),
        (213, (UNTRIM_KIND,), lambda args: args.get('remove') == NATIVE_UNTRIM),
        (NATIVE_MULTI_UNTRIM_ARCHIVE,(UNTRIM_KIND,),lambda args: args.get('remove')==NATIVE_MULTI_UNTRIM),
        (MANIFOLD_STITCH_ARCHIVE_VERSION, (CLOSED_STITCH_KIND,), lambda args: args.get('mode') == MANIFOLD_STITCH_MODE),
        (CAVITY_STITCH_ARCHIVE,(CLOSED_STITCH_KIND,),lambda args:args.get('mode')==CAVITY_STITCH_MODE),
        (INDEPENDENT_STITCH_ARCHIVE,(CLOSED_STITCH_KIND,),lambda args:args.get('mode')==INDEPENDENT_STITCH_MODE),
        (SPLIT_PROJECTED_SPLINE_ARCHIVE, (SPLIT_PROJECTED_SPLINE_KIND, SPLIT_PROJECTED_SPLINE_INNER), None),
        (MULTI_PROJECTED_SPLINE_SPLIT_ARCHIVE, (SPLIT_PROJECTED_SPLINE_KIND,),
         lambda args: isinstance(args.get('profiles'), list) and len(args['profiles']) > 1),
        (MULTI_PROJECTED_SPLINE_SPLIT_ARCHIVE, (SPLIT_PROJECTED_SPLINE_INNER,),
         lambda args: SPLIT_REGION_REFERENCE in args),
        (CONCAVE_SPLINE_TRIM_ARCHIVE, (CONCAVE_SPLINE_TRIM_KIND,), None),
        (PRESERVE_CONCAVE_TRIM_ARCHIVE, (CONCAVE_SPLINE_TRIM_KIND,),
         lambda args: args.get(PRESERVE_SPLINE_TRIM_HOLES) is True),
        (CONIC_SPLINE_TRIM_ARCHIVE, (CONIC_SPLINE_TRIM_KIND,), None),
        (MIXED_SPLINE_TRIM_ARCHIVE, (CONIC_SPLINE_TRIM_KIND,),
         lambda args: isinstance(args.get('profiles'), list) and len(args['profiles']) > 1),
        (PRESERVE_CONIC_TRIM_ARCHIVE, (CONIC_SPLINE_TRIM_KIND,),
         lambda args: args.get(PRESERVE_SPLINE_TRIM_HOLES) is True),
        (TRIM_POLYNOMIAL_POLYGON_ARCHIVE, (TRIM_POLYNOMIAL_POLYGON_KIND,), None),
        (MULTI_POLYGON_TRIM_ARCHIVE, (TRIM_POLYNOMIAL_POLYGON_KIND,),
         lambda args: isinstance(args.get('profiles'), list) and len(args['profiles']) > 1),
        (PRESERVE_SPLINE_TRIM_HOLES_ARCHIVE, (TRIM_POLYNOMIAL_POLYGON_KIND,),
         lambda args: args.get(PRESERVE_SPLINE_TRIM_HOLES) is True),
        (PARAMETRIC_SURFACE_EXTEND_VERSION, (EXTEND_PARAMETRIC_SURFACE_KIND, TRIM_PARAMETRIC_SURFACE_KIND), None),
        (GENERATED_SURFACE_RANGE_ARCHIVE,(EXTEND_PARAMETRIC_SURFACE_KIND,TRIM_PARAMETRIC_SURFACE_KIND),generated_range_used),
        (PRESERVE_SPLINE_RANGE_HOLES_ARCHIVE,(TRIM_PARAMETRIC_SURFACE_KIND,EXTEND_PARAMETRIC_SURFACE_KIND),
         lambda args: PRESERVE_SPLINE_RANGE_HOLES in args),
        (MULTI_SURFACE_EXTENSION_ARCHIVE, (EXTEND_PARAMETRIC_SURFACE_KIND,), lambda args: MULTI_SURFACE_EXTENSION in args),
        (HINGED_SURFACE_ARCHIVE, (EXTEND_HINGED_SURFACE_KIND,), None),
        (FREEFORM_OFFSET_ARCHIVE, (FREEFORM_OFFSET_KIND,), None),
        (FREEFORM_THICKEN_ARCHIVE, (FREEFORM_THICKEN_KIND,), None),
    )
    by_kind = {}
    for version, kinds, accepts in reversed(introduced):
        for kind in kinds:
            by_kind.setdefault(kind, []).append((version, accepts))
    required = 0
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(features := graph.get('features'), list):
            continue
        for step in features:
            if (not isinstance(step, dict) or not isinstance(kind := step.get('kind'), str)
                    or not isinstance(args := step.get('parameters'), dict)):
                continue
            for version, accepts in by_kind.get(kind, ()):
                if version <= required:
                    break
                if accepts is None or accepts(args):
                    required = version
                    break
    return required


def _uses_extended_assembly(manifest):
    from UI.model.component_axis_pattern import COMPONENT_AXIS_PATTERN
    from UI.model.component_graph import COMPONENT_MIRROR_KIND
    from UI.model.component_path_pattern import COMPONENT_PATH

    from UI.model.component_placement import PLACEMENT_KIND

    return (has_component_manifest(manifest, (COMPONENT_MIRROR_KIND, 'component_contact_settings'))
            or any({'space', 'contact'} & args.keys() for args in _feature_records(manifest, PLACEMENT_KIND))
            or any({'rotation', COMPONENT_AXIS_PATTERN, COMPONENT_PATH} & args.keys()
                   for args in _feature_records(manifest, LINKED_KIND)))


def save_snapshot(path, current, undo, redo, planes=None, timeline=None, feature_graph=None, graph_history=None,
                  visibility=None, *, units='mm', sketch_draft=None, view=None, meshes=(), canvas_image=None):
    meshes = mesh_document(meshes)
    if current is None:
        if not meshes and canvas_image is None and feature_graph is None and sketch_draft is None and not any(
                shape is not None for shape in (*undo, *redo)):
            raise ValueError('Create a solid before saving a model snapshot.')
    elif not current.solids():
        raise ValueError('The current model does not contain a solid.')
    if len(undo) > MAX_HISTORY or len(redo) > MAX_HISTORY:
        raise ValueError('The model history is too large to save.')
    path = Path(path)
    plane_data = validate_planes(planes or [])
    timeline_data = validate_timeline(timeline, len(undo), len(redo))
    manifest = {'format': 'FluentCAD-solid-snapshot', 'version': 1,
                'undo': [x is not None for x in undo], 'redo': [x is not None for x in redo],
                'planes': plane_data, 'timeline': timeline_data, 'units': validate_units(units)}
    if meshes:
        # Older versions must not silently open and resave a mesh document
        # as geometry-free (or drop the mesh part of a mixed document).
        manifest['version'] = 2
        manifest['meshes'] = [mesh.metadata() for mesh in meshes]
    if canvas_image is not None:
        if not isinstance(canvas_image, CanvasImage):
            raise ValueError('Invalid embedded canvas image.')
        canvas_image.validate_png()
        # Older readers don't understand canvases and must not resave mixed
        # documents after silently dropping the source image.
        manifest['version'] = 3
        manifest['canvas_image'] = canvas_image.serialize()
    if visibility is not None:
        manifest['visibility'] = validate_visibility(visibility)
    if view is not None:
        manifest['view'] = validate_document_view(view)
    if current is None:
        manifest['has_current'] = False
    if feature_graph is not None:
        graph_data = feature_graph.to_data()
        rebuilt_graph = FeatureGraph.from_data(graph_data, previous=feature_graph)
        if current is None:
            if rebuilt_graph.latest_solid is not None or undo or redo:
                raise ValueError('Inconsistent parametric document without a solid.')
        manifest['feature_graph'] = graph_data
        manifest['graph_history'] = validate_graph_history(graph_history)
    if sketch_draft is not None:
        graph, sketch_id, is_new = validate_sketch_draft(sketch_draft, previous=feature_graph)
        manifest['sketch_draft'] = {'graph': graph.to_data(), 'sketch_id': sketch_id, 'is_new': is_new}
    if has_component_manifest(manifest):
        manifest['version'] = 4
    if has_surface_manifest(manifest):
        manifest['version'] = 5
    if has_component_manifest(manifest, (PLACEMENT_KIND,)):
        manifest['version'] = 6
    if has_component_manifest(manifest, (JOINT_ORIGIN,)):
        manifest['version'] = 7
    if has_component_manifest(manifest, (JOINT_BETWEEN_FACES,)):
        manifest['version'] = 8
    if has_component_manifest(manifest, (JOINT_EDGE_INTERSECTION,)):
        manifest['version'] = 9
    caps = _joint_frame_capabilities(manifest)
    has_joint_adjustments, has_joint_direction, has_body_lock, has_multiple_rigid, has_target_adjustment = caps
    if has_joint_adjustments:
        manifest['version'] = 10
    if has_component_manifest(manifest, JOINT_CENTER_KINDS):
        manifest['version'] = 11
    if has_joint_direction:
        manifest['version'] = 12
    if has_body_lock or has_component_manifest(manifest, (RIGID_JOINT_KIND,)):
        manifest['version'] = 13
    if has_multiple_rigid:
        manifest['version'] = 14
    if has_target_adjustment or has_sketch_line_blend_manifest(manifest):
        manifest['version'] = 15
    if _uses_v16_data(manifest):
        manifest['version'] = 16
    if _uses_v17_data(manifest):
        manifest['version'] = 17
    if _uses_v18_data(manifest):
        manifest['version'] = 18
    if has_component_manifest(manifest, (SLIDER_JOINT_KIND, SWEEP_ARC_SURFACE_KIND)):
        manifest['version'] = 19
    if _uses_v20_data(manifest):
        manifest['version'] = 20
    if _uses_v21_data(manifest):
        manifest['version'] = 21
    if has_component_manifest(manifest, (PIN_SLOT_JOINT_KIND, RESTORE_OUTER_TRIM_KIND)):
        manifest['version'] = 22
    if has_component_manifest(manifest, (PLANAR_JOINT_KIND, EXTEND_OPPOSITE_SURFACE_KIND)):
        manifest['version'] = 23
    if has_component_manifest(manifest, (BALL_JOINT_KIND, TWO_POINT_PATCH_KIND)):
        manifest['version'] = 24
    if has_component_manifest(manifest, (RIGID_GROUP_KIND, CYLINDRICAL_THICKEN_KIND)):
        manifest['version'] = 25
    if _uses_v26_data(manifest):
        manifest['version'] = 26
    if _uses_v27_data(manifest):
        manifest['version'] = 27
    if _uses_v28_data(manifest):
        manifest['version'] = 28
    if has_custom_zebra_manifest(manifest):
        manifest['version'] = 29
    if _uses_v30_data(manifest):
        manifest['version'] = 30
    if _uses_v31_data(manifest):
        manifest['version'] = 31
    if has_component_manifest(manifest, ('sheet_base_flange',)):
        manifest['version'] = 32
    if has_component_manifest(manifest, ('plastic_screw_boss',)):
        manifest['version'] = 33
    if has_component_manifest(manifest, ('sheet_edge_flange',)):
        manifest['version'] = 34
    if has_component_manifest(manifest, ('sheet_flat_pattern',)):
        manifest['version'] = 35
    if any(mesh.face_groups for mesh in meshes):
        manifest['version'] = 36
    if _uses_arc_tangent_dimension(manifest):
        manifest['version'] = 37
    if (has_periodic_fit_spline_manifest(manifest) or has_interior_fit_tangent_manifest(manifest)
            or has_fit_curvature_manifest(manifest)):
        manifest['version'] = 38
    if has_sketch_curve_blend_manifest(manifest) or has_v39_sketch_constraint(manifest):
        manifest['version'] = 39
    if has_v40_sketch_offset_manifest(manifest) or has_v40_sketch_corner_manifest(manifest):
        manifest['version'] = 40
    if has_v41_sketch_pattern_manifest(manifest):
        manifest['version'] = 41
    if has_advanced_sketch_text_manifest(manifest) or has_canvas_placement_manifest(manifest):
        manifest['version'] = 42
    if has_v43_construction_manifest(manifest):
        manifest['version'] = 43
    if has_v44_thin_chain_manifest(manifest) or has_v44_extrude_options(manifest):
        manifest['version'] = 44
    if has_component_manifest(manifest, (PIPE_KIND,)) or has_v45_sweep_options(manifest):
        manifest['version'] = 45
    if has_v46_loft_options(manifest):
        manifest['version'] = 46
    if _uses_v47_hole_options(manifest):
        manifest['version'] = 47
    if _uses_v48_edge_treatments(manifest):
        manifest['version'] = 48
    if _uses_v49_modify(manifest):
        manifest['version'] = 49
    if has_component_manifest(manifest, ('replace_face', 'delete_face_heal', 'move_planar_faces')):
        manifest['version'] = 50
    if _uses_v51_align(manifest):
        manifest['version'] = 51
    if has_component_manifest(manifest, ('face_pattern',)):
        manifest['version'] = 52
    if _uses_v53_body_pattern(manifest):
        manifest['version'] = 53
    if _uses_v54_feature_pattern(manifest):
        manifest['version'] = 54
    if _uses_v55_construction_pattern(manifest):
        manifest['version'] = 55
    if _uses_v56_mirror(manifest):
        manifest['version'] = 56
    if _uses_v57_native_emboss(manifest):
        manifest['version'] = 57
    if _uses_v58_quantity_expressions(manifest):
        manifest['version'] = 58
    if _uses_v59_text_user_parameters(manifest):
        manifest['version'] = 59
    if _uses_v60_model_dimension_links(manifest):
        manifest['version'] = 60
    if has_component_manifest(manifest, ('base_feature',)):
        manifest['version'] = 61
    if _uses_v62_component_properties(manifest):
        manifest['version'] = 62
    if has_component_manifest(manifest, (REMOVE_KIND,)):
        manifest['version'] = 63
    if has_component_manifest(manifest, (LINKED_KIND, REMOVE_MEMBER_KIND)):
        manifest['version'] = 64
    if has_component_manifest(manifest, (EXTERNAL_KIND,)):
        manifest['version'] = 65
    if has_component_manifest(manifest, (DETACHED_KIND,)):
        manifest['version'] = 66
    if has_component_manifest(manifest, DERIVED_KINDS):
        manifest['version'] = 67
    if has_component_manifest(manifest, (DERIVE_SKETCH_KIND,)):
        manifest['version'] = 68
    if _uses_assembly_context(manifest):
        manifest['version'] = 69
    if _uses_extended_joint_limits(manifest):
        manifest['version'] = 70
    if _uses_joint_symbols(manifest):
        manifest['version'] = 71
    if _uses_scalar_motion_links(manifest):
        manifest['version'] = 72
    if has_component_manifest(manifest, (POSITION_SET_KIND,)):
        manifest['version'] = 73
    if has_component_manifest(manifest, (RIGID_POSITION_SET_KIND,)):
        manifest['version'] = 74
    if has_environment_analysis_manifest(manifest):
        manifest['version'] = 75
    if manifest.get('view', {}).get('face_appearances'):
        manifest['version'] = 76
    if has_appearance_asset_manifest(manifest):
        manifest['version'] = 77
    if has_appearance_finish_manifest(manifest):
        manifest['version'] = 78
    if _has_face_pattern_manifest(manifest):
        manifest['version'] = 79
    manifest['version'] = max(manifest['version'], _form_archive_version(manifest),
                              FACETED_SURFACE_ARCHIVE if has_component_manifest(manifest,(FACETED_SURFACE_KIND,)) else 0,
                              MATERIAL_IDENTITY_ARCHIVE if material_identity_archive_used(manifest) else 0,
                              _advanced_projection_archive_version(manifest),
                              DESIGN_INTENT_ARCHIVE_VERSION if _uses_typed_design_capabilities(manifest) else 0,
                              COMPONENT_OPACITY_ARCHIVE_VERSION if _uses_component_opacities(manifest) else 0,
                              COMPONENT_ORIGIN_ARCHIVE_VERSION if _uses_component_origin_visibility(manifest) else 0,
                              COMPONENT_SKETCH_ARCHIVE_VERSION if _uses_component_sketches(manifest) else 0,
                              ORIENTED_VIEWCUBE_ARCHIVE_VERSION if _uses_oriented_viewcube(manifest) else 0,
                              SHELL_REGION_SET_ARCHIVE_VERSION if has_shell_region_bookmarks(manifest.get('view')) else 0,
                              EXTRUSION_SHELL_REGION_ARCHIVE if has_extrusion_shell_region_bookmarks(manifest.get('view')) else 0,
                              LOFT_SHELL_REGION_ARCHIVE if has_loft_shell_region_bookmarks(manifest.get('view')) else 0,
                              MESH_ATTACHMENT_ARCHIVE_VERSION if has_mesh_attachments(manifest.get('meshes')) else 0,
                              MIXED_FIT_HANDLES_ARCHIVE if has_mixed_fit_handles(_snapshot_graph_records(manifest)) else 0,
                              PERIODIC_FIT_TANGENTS_ARCHIVE if has_periodic_fit_tangents_manifest(manifest) else 0,
                              PERIODIC_FIT_CURVATURES_ARCHIVE if has_periodic_fit_curvatures_manifest(manifest) else 0,
                              MESH_COMPONENT_POSE_ARCHIVE if has_component_manifest(manifest, (MESH_COMPONENT_POSE,)) else 0,
                              PLACED_PRIMITIVE_ARCHIVE if _uses_placed_primitive(manifest) else 0,
                              HEAL_ADVANCED_PARTITIONS_VERSION if _uses_advanced_seam_heal(manifest) else 0,
                              CONE_VECTOR_SPLIT_VERSION if _uses_cone_vector_split(manifest) else 0,
                              CLOSEST_ROUND_CURVES_SPLIT_VERSION if _uses_closest_round_curves_split(manifest) else 0,
                              MERIDIAN_SPLINE_SPLIT_VERSION if _uses_closest_round_curves_split(manifest, MERIDIAN_SPLINE_SPLIT) else 0,
                              EQUATORIAL_SPLINE_SPLIT_VERSION if _uses_closest_round_curves_split(manifest, EQUATORIAL_SPLINE_SPLIT) else 0,
                              CENTRAL_CONIC_SPHERE_SPLIT_VERSION if _uses_closest_round_curves_split(manifest, CENTRAL_CONIC_SPHERE_SPLIT) else 0,
                              TRIMMED_CONIC_SPHERE_SPLIT_VERSION if _uses_closest_round_curves_split(manifest, TRIMMED_CONIC_SPHERE_SPLIT) else 0,
                              PLANAR_NATIVE_CONIC_SPLIT_VERSION if _uses_closest_round_curves_split(manifest, PLANAR_NATIVE_CONIC_SPLIT) else 0,
                              COMPLETE_SURFACE_SPLIT_VERSION if _uses_closest_round_curves_split(manifest, COMPLETE_SURFACE_SPLIT) else 0,
                              RADIAL_REFERENCE_DISPLAY_ARCHIVE if _uses_radial_reference_display(manifest) else 0,
                              ODD_POLYGON_DIAMETER_ARCHIVE if _uses_odd_polygon_diameter(manifest) else 0,
                              ANGULAR_LABEL_RADIUS_ARCHIVE if _uses_angular_label_radius(manifest) else 0,
                              ANGULAR_ADJACENT_ARCHIVE if _uses_adjacent_angular_label(manifest) else 0,
                              FACE_MIXED_SEEDS_ARCHIVE if _uses_mixed_face_pattern(manifest) else 0,
                              MIXED_FACE_MIRROR_ARCHIVE if _uses_mixed_face_mirror(manifest) else 0,
                              MODELED_TAPER_TAP_ARCHIVE if _uses_modeled_taper_tap(manifest) else 0,
                              MODELED_TAPER_SINK_ARCHIVE if _uses_modeled_taper_sink(manifest) else 0,
                              CURVED_RAIL_SCALE_ARCHIVE if _uses_curved_rail_scale(manifest) else 0,
                              SYNCHRONIZED_CURVED_RAIL_ARCHIVE if _uses_synchronized_rail(manifest) else 0,
                              CIRCULAR_CHAIN_ARCHIVE if _uses_circular_guide_chain(manifest) else 0,
                              SPATIAL_RAIL_ROTATION_ARCHIVE if _uses_spatial_rail_rotation(manifest) else 0,
                              PLANAR_NORMAL_RAIL_ARCHIVE if _uses_planar_normal_rail(manifest) else 0,
                              CLOSED_CIRCULAR_RAIL_ARCHIVE if _uses_closed_circular_rail(manifest) else 0,
                              INTERIOR_GUIDE_ARCHIVE if interior_guide_archive_used(manifest) else 0,
                              ROUND_GUIDE_PATH_ARCHIVE if round_guide_path_archive_used(manifest) else 0,
                              INDEPENDENT_GUIDE_ARCHIVE if independent_guide_archive_used(manifest) else 0,
                              ISO_GUIDE_PATH_ARCHIVE if iso_guide_path_archive_used(manifest) else 0,
                              DIRECT_DOCUMENT_ARCHIVE if validate_direct_document_archive(manifest) else 0,
                              COMPONENT_EXTRUDE_ARCHIVE if component_extrude_archive_used(manifest) else 0,
                              OWNED_EXTRUDE_PROFILES_ARCHIVE if owned_extrude_profiles_archive_used(manifest) else 0,
                              COMPONENT_REVOLVE_ARCHIVE if component_revolve_archive_used(manifest) else 0,
                              COMPONENT_LOFT_ARCHIVE if component_loft_archive_used(manifest) else 0,
                              COMPONENT_SWEEP_ARCHIVE if component_sweep_archive_used(manifest) else 0,
                              COMPONENT_PIPE_ARCHIVE if component_pipe_archive_used(manifest) else 0,
                              COMPONENT_COMBINE_ARCHIVE if component_combine_archive_used(manifest) else 0,
                              COMPONENT_SPLIT_ARCHIVE if component_split_archive_used(manifest) else 0,
                              COMPONENT_SPLIT_PLANES_ARCHIVE if component_split_planes_archive_used(manifest) else 0,
                              COMPONENT_SPLIT_FACE_ARCHIVE if component_split_face_archive_used(manifest) else 0,
                              COMPONENT_COMBINE_MULTI_ARCHIVE if component_combine_multi_archive_used(manifest) else 0,
                              COMPONENT_COIL_ARCHIVE if component_coil_archive_used(manifest) else 0,
                              GENERATED_SPLIT_ARCHIVE if generated_split_archive_used(manifest) else 0,
                              HOLED_SPLINE_SPLIT_ARCHIVE if generated_split_archive_used(manifest, holed=True) else 0,
                              GENERATED_VECTOR_SPLIT_ARCHIVE if _uses_generated_vector_split(manifest) else 0,
                              SPLINE_ISO_SPLIT_ARCHIVE if _uses_spline_iso_split(manifest) else 0,
                              RATIONAL_SPLINE_SPLIT_ARCHIVE if _uses_spline_iso_split(manifest, RATIONAL_SPLINE_SPLIT) else 0,
                              WEIGHTED_SPLINE_SPLIT_ARCHIVE if _uses_spline_iso_split(manifest, WEIGHTED_SPLINE_SPLIT) else 0,
                              CONIC_SPLINE_SPLIT_ARCHIVE if _uses_spline_iso_split(manifest, CONIC_SPLINE_SPLIT) else 0,
                              CONIC_SPLINE_OPENINGS_ARCHIVE if _uses_conic_openings_split(manifest) else 0,
                              CURVES_SPLINE_OPENINGS_ARCHIVE if _uses_spline_iso_split(manifest, CURVES_SPLINE_OPENINGS_SPLIT) else 0,
                              COMPONENT_DATUM_ARCHIVE if component_datum_archive_used(manifest) else 0,
                              NESTED_COMPONENT_DATUM_ARCHIVE if nested_component_datum_archive_used(manifest) else 0,
                              STEPPED_ROUND_ARCHIVE if _uses_stepped_round_offsets(manifest) else 0,
                              SPATIAL_COORDINATE_LINK_ARCHIVE if _uses_spatial_coordinate_links(manifest) else 0,
                              CYLINDRICAL_BORE_CAP_OFFSET_ARCHIVE if _uses_cylindrical_bore_cap_offset(manifest) else 0,
                              CYLINDRICAL_PASSAGE_OFFSET_ARCHIVE if _uses_cylindrical_passage_offset(manifest) else 0,
                              TAPERED_PASSAGE_OFFSET_ARCHIVE if _uses_tapered_passage_offset(manifest) else 0,
                              TAPERED_PASSAGE_WALL_OFFSET_ARCHIVE if _uses_tapered_passage_wall_offset(manifest) else 0,
                              TAPERED_PASSAGE_REPLACEMENT_ARCHIVE if _uses_tapered_passage_replacement(manifest) else 0,
                              TAPERED_PASSAGE_WALL_REPLACEMENT_ARCHIVE if _uses_tapered_passage_wall_replacement(manifest) else 0,
                              TAPERED_PASSAGE_STOCK_MOVE_ARCHIVE if _uses_tapered_passage_stock_move(manifest) else 0,
                              STEPPED_ROUND_REPLACEMENT_ARCHIVE if _uses_stepped_round_replacement(manifest) else 0,
                              SPHERICAL_BAND_TRANSITION_ARCHIVE if _uses_spherical_band_transition(manifest) else 0,
                              SPLINE_CAP_REPLACEMENT_ARCHIVE if _uses_spline_cap_replacement(manifest) else 0,
                              ROUND_PRISMATIC_CAP_ARCHIVE if _uses_round_prism_cap(manifest) else 0,
                              PRESERVED_EXTERNAL_ARCHIVE if preserved_external_archive_used(manifest) else 0,
                              ADVANCED_SOLID_OFFSETS_VERSION if _uses_advanced_solid_offsets(manifest) else 0,
                              SPLIT_FACE_TOOL_OPTIONS_VERSION if _uses_split_face_tool_options(manifest) else 0,
                              HEAL_CURVED_MOUTHS_VERSION if _uses_curved_blind_mouths(manifest) else 0,
                              HEAL_PARTITIONED_MOUTHS_ARCHIVE if _uses_partitioned_blind_mouths(manifest) else 0,
                              BOUNDARY_FILL_GROUPS_VERSION if _uses_boundary_action_groups(manifest) else 0,
                              ROUND_PAIR_ANGLES_VERSION if _uses_round_draft_pair(manifest) else 0,
                              ROUND_SHELL_WALLS_VERSION if _uses_independent_round_shell(manifest) else 0,
                              DRAFT_FACE_ANGLES_VERSION if _uses_draft_face_angles(manifest) else 0,
                              TAPERED_FULL_ROUND_VERSION if _uses_tapered_full_round(manifest) else 0,
                              PRISMATIC_SIDE_WALLS_VERSION if _uses_prismatic_side_wall_mode(manifest) else 0,
                              NATIVE_SPLIT_REVIEW_VERSION if _uses_native_split_review(manifest) else 0,
                              NATIVE_BATCH_SPLINE_RANGE_VERSION if _uses_native_batch_extension(manifest, NATIVE_SPLINE_RANGE_ROW) else 0,
                              NATIVE_BATCH_GENERATED_EXTENT_VERSION if _uses_native_batch_extension(manifest, NATIVE_GENERATED_EXTENT_ROW) else 0,
                              HINGED_SPLIT_ARCHIVE if _uses_native_batch_extension(manifest, HINGED_SHEET_ROW) else 0,
                              HINGED_SINGLE_ARCHIVE if _uses_single_hinged_tool(manifest) else 0,
                              MOVE_OPENING_GROUPS_VERSION if _uses_move_opening_groups(manifest) else 0,
                              MOVE_BLIND_POCKETS_ARCHIVE if _uses_move_blind_pockets(manifest) else 0,
                              MOVE_BLIND_POCKET_GROUPS_ARCHIVE if _uses_move_blind_pocket_groups(manifest) else 0,
                              MOVE_CURVED_BLIND_ARCHIVE if _uses_move_curved_blind_pockets(manifest) else 0,
                              MOVE_CURVED_BLIND_GROUPS_ARCHIVE if _uses_move_curved_blind_groups(manifest) else 0,
                              DUAL_CAP_REPLACEMENT_VERSION if _uses_dual_prismatic_caps(manifest) else 0,
                              MOVE_FACE_GROUPS_VERSION if _uses_move_face_groups(manifest) else 0,
                              MOVE_AXIAL_CAPS_ARCHIVE if _uses_move_axial_caps(manifest) else 0,
                              MOVE_PRISMATIC_ENDS_ARCHIVE if _uses_move_prismatic_ends(manifest) else 0,
                              MOVE_ROUND_ENDS_ARCHIVE if _uses_move_round_ends(manifest) else 0,
                              MOVE_MIXED_ENDS_ARCHIVE if _uses_move_mixed_ends(manifest) else 0,
                              SHELL_FACE_WALLS_VERSION if _uses_shell_face_walls(manifest) else 0,
                              BOUNDARY_TOOL_OPTIONS_VERSION if _uses_boundary_tool_options(manifest) else 0,
                              COMBINE_BODY_GROUPS_VERSION if _uses_combine_body_groups(manifest) else 0,
                              BOUNDARY_ANALYTIC_VERSION if _uses_boundary_analytic_review(manifest) else 0,
                              COMBINE_BODY_BATCH_VERSION if _uses_combine_body_batch(manifest) else 0,
                              TILTED_CAP_REPLACEMENT_VERSION if _uses_tilted_cap_replacement(manifest) else 0,
                              HEAL_BLIND_POCKETS_VERSION if _uses_blind_pocket_heal(manifest) else 0,
                              HEAL_NATIVE_THROUGH_ARCHIVE if _uses_native_through_heal(manifest) else 0,
                              HEAL_CURVED_THROUGH_ARCHIVE if _uses_curved_through_heal(manifest) else 0,
                              MOVE_NATIVE_THROUGH_ARCHIVE if _uses_native_through_move(manifest) else 0,
                              MOVE_NATIVE_THROUGH_GROUPS_ARCHIVE if _uses_native_through_groups(manifest) else 0,
                              NATIVE_THROUGH_ROTATION_ARCHIVE if _uses_native_through_rotation(manifest) else 0,
                              NATIVE_THROUGH_CURVED_MOVE_ARCHIVE if _uses_native_curved_move(manifest) else 0,
                              CLIP_AXIAL_SPLIT_VERSION if _uses_clipped_axial_split(manifest) else 0,
                              SPLIT_FACE_GROUPS_VERSION if _uses_split_face_groups(manifest) else 0,
                              MIXED_BATCH_VERSION if _uses_mixed_batch_split(manifest) else 0,
                              CLIP_PLANAR_SPLIT_VERSION if _uses_clipped_planar_split(manifest) else 0,
                              NATIVE_EDGE_SPLIT_VERSION if _uses_native_edge_split(manifest) else 0,
                              EXTENDED_ROUND_SPLIT_VERSION if _uses_extended_round_split(manifest) else 0,
                              MIXED_RULE_ARCHIVE if _uses_mixed_rule(manifest) else 0,
                              CIRCULAR_CHORD_ARCHIVE if _uses_circular_chord(manifest) else 0,
                              ARC_RADIUS_ARCHIVE if _uses_arc_radius(manifest) else 0,
                              NATIVE_RADIUS_ARCHIVE if _uses_native_radius(manifest) else 0,
                              RATIONAL_RADIUS_ARCHIVE if _uses_rational_radius(manifest) else 0,
                              CLOSED_POLYGON_RING_ARCHIVE if _uses_closed_polygon_ring(manifest) else 0,
                              CLOSED_POLYGON_BORE_ARCHIVE if _uses_closed_polygon_bore(manifest) else 0,
                              CLOSED_POLYGON_CORNERS_ARCHIVE if _uses_closed_polygon_corners(manifest) else 0,
                              CLOSED_POLYGON_RESAMPLE_ARCHIVE if _uses_closed_polygon_resample(manifest) else 0,
                              ELLIPTICAL_POLYGON_RING_ARCHIVE if _uses_elliptical_polygon_ring(manifest) else 0,
                              ELLIPTICAL_POLYGON_CORRESPONDENCE_ARCHIVE if _uses_elliptical_polygon_correspondence(manifest) else 0,
                              ELLIPTICAL_POLYGON_BORE_ARCHIVE if _uses_elliptical_polygon_bores(manifest) else 0,
                              ELLIPTICAL_POLYGON_COMBINED_ARCHIVE if _uses_elliptical_polygon_combined(manifest) else 0,
                              NATIVE_LOFT_BORE_ARCHIVE if _uses_native_loft_bores(manifest) else 0,
                              NATIVE_OPEN_LOFT_BORE_ARCHIVE if _uses_native_open_loft_bores(manifest) else 0,
                              CLOSED_POLYGON_MULTI_BORE_ARCHIVE if _uses_closed_polygon_multi_bore(manifest) else 0,
                              NATIVE_CHORD_ARCHIVE if _uses_native_chord(manifest) else 0,
                              _round_profile_archive(manifest),
                              CIRCULAR_CHAMFER_ARCHIVE if _uses_circular_chamfer(manifest) else 0,
                              EXTENDED_ROUND_ARCHIVE if _uses_extended_round(manifest) else 0,
                              THREAD_STATION_ARCHIVE if _uses_thread_stations(manifest) else 0,
                              THREAD_SET_ARCHIVE if _uses_thread_face_sets(manifest) else 0,
                              PLANAR_HOLE_LIMIT_ARCHIVE if _uses_planar_hole_options(manifest) else 0,
                              HOLE_RIMS_ARCHIVE if _uses_hole_rims(manifest) else 0,
                              ROUND_HOLE_LIMIT_ARCHIVE if _uses_round_hole_limit(manifest) else 0,
                              HOLE_REFERENCE_ARCHIVE if _uses_circular_hole_reference(manifest) else 0,
                              MODEL_GUIDE_ARCHIVE if _uses_native_sweep_guide(manifest) else 0,
                              EXACT_PARALLEL_ARCHIVE if any(EXACT_PARALLEL_SWEEP in args for args in _feature_records(manifest, 'sweep')) else 0,
                              EXACT_PARALLEL_TWIST_ARCHIVE if _uses_exact_parallel_twist(manifest) else 0,
                              EXACT_PARALLEL_TAPER_ARCHIVE if any(EXACT_PARALLEL_TAPER in args for args in _feature_records(manifest, 'sweep')) else 0,
                              POLYGON_PARALLEL_TAPER_ARCHIVE if any(POLYGON_PARALLEL_TAPER in args for args in _feature_records(manifest, 'sweep')) else 0,
                              _sketch_construction_archive_version(manifest),
                              _sheet_archive_version(manifest),
                              _drawing_archive_version(manifest),
                              _ROUND_SURFACE_ARCHIVE_VERSION if _uses_round_surface(manifest) else 0,
                              SPLINE_SURFACE_EXTRUDE_ARCHIVE if _uses_spline_surface_extrude(manifest) else 0,
                              SPLINE_SURFACE_REVOLVE_ARCHIVE if _uses_spline_surface_revolve(manifest) else 0,
                              SURFACE_EXTRUDE_OFFSET_ARCHIVE if _uses_offset_surface_extrude(manifest) else 0,
                              EXTRUDE_TO_SOLID_TARGET_ARCHIVE if _uses_solid_face_surface_extrude(manifest) else 0,
                              EXTRUDE_TO_RULED_TARGET_ARCHIVE if _uses_ruled_surface_extrude(manifest) else 0,
                              EXTRUDE_TO_ANGLED_OBJECT_ARCHIVE if _uses_angled_surface_extrude(manifest) else 0,
                              EXTRUDE_TO_OBJECT_ARCHIVE if _uses_object_surface_extrude(manifest) else 0,
                              SURFACE_EXTRUDE_EXTENT_ARCHIVE if _uses_surface_extrude_extent(manifest) else 0,
                              SURFACE_EXTRUDE_CHAIN_ARCHIVE if _uses_surface_extrude_chain(manifest) else 0,
                              _TANGENT_RELATIONSHIP_ARCHIVE_VERSION if _uses_tangent_relationship(manifest) else 0,
                              _surface_archive_version(manifest),
                              _GROUND_ARCHIVE_VERSION if _uses_ground_display(manifest) else 0,
                              _MEAN_CURVATURE_ARCHIVE_VERSION if has_mean_curvature_manifest(manifest) else 0,
                              _ASSEMBLY_ARCHIVE_VERSION if _uses_extended_assembly(manifest) else 0,
                              _NESTED_ASSEMBLY_ARCHIVE_VERSION if _uses_nested_assembly(manifest) else 0,
                              _MATERIAL_COLOR_ARCHIVE_VERSION
                              if has_material_base_color(_snapshot_graph_records(manifest)) else 0,
                              _FACE_IMAGE_ARCHIVE_VERSION if has_face_image_pattern(manifest) else 0,
                              CYLINDER_PATTERN_ARCHIVE_VERSION if has_cylinder_pattern_manifest(manifest) else 0,
                              SECTION_SUPPORT_ARCHIVE_VERSION if has_section_support_manifest(manifest) else 0,
                              ROUND_PATTERN_ARCHIVE_VERSION if has_new_round_pattern_manifest(manifest) else 0,
                              TORUS_SURFACE_ARCHIVE_VERSION if _uses_toroidal_surface(manifest) else 0,
                              ROTARY_SECTOR_ARCHIVE if _uses_rotary_solid_sweep(manifest) else 0,
                              _SOLID_SWEEP_ARCHIVE_VERSION if _legacy_solid_sweep_version(manifest) else 0,
                              DERIVE_PARAMETER_ARCHIVE if _uses_derive_parameters(manifest) else 0,
                              TRANSLATION_ARCHIVE if any(TRANSLATION_MODE in args for args in _feature_records(manifest, 'linear_solid_sweep')) else 0,
                              _FULL_REVOLUTION_ARCHIVE_VERSION if _uses_full_revolution(manifest) else 0,
                              _MODEL_SWEEP_CHAIN_ARCHIVE_VERSION
                              if any(SOLID_PATH_CHAIN in args for args in _feature_records(manifest, 'sweep')) else 0,
                              _RULED_SURFACE_LOFT_ARCHIVE_VERSION
                              if any(_feature_records(manifest, 'ruled_surface_loft')) else 0,
                              _MERIDIAN_SWEEP_ARCHIVE_VERSION
                              if any('meridian_section' in args for args in _feature_records(manifest, 'sweep_arc_surface')) else 0,
                              _RAIL_PREFIX_ARCHIVE_VERSION
                              if any(RAIL_PREFIX in args for args in _feature_records(manifest, 'sweep')) else 0,
                              _SURFACE_FRACTION_ARCHIVE_VERSION if _uses_surface_path_fraction(manifest) else 0,
                              _ROUND_FACE_EDIT_ARCHIVE_VERSION if _uses_round_face_edits(manifest) else 0,
                              _EXACT_FACE_OFFSET_ARCHIVE_VERSION if _uses_exact_face_offset(manifest) else 0,
                              _OFFSET_FACE_SETS_ARCHIVE_VERSION if _uses_face_offset_sets(manifest) else 0,
                              _MULTI_PLANE_SPLIT_ARCHIVE_VERSION if _uses_multi_plane_split(manifest) else 0,
                              _MIXED_SPLIT_ARCHIVE_VERSION if _uses_mixed_body_split(manifest) else 0,
                              _REFERENCED_SCALE_ARCHIVE_VERSION if _uses_referenced_scale(manifest) else 0,
                              _COORDINATED_FACE_ARCHIVE_VERSION if _uses_coordinated_face_edits(manifest) else 0,
                              _REFERENCED_MOVE_ARCHIVE_VERSION if _uses_referenced_move(manifest) else 0,
                              _PROJECTED_FACE_SPLIT_ARCHIVE_VERSION if _uses_projected_face_split(manifest) else 0,
                              _ADVANCED_TAP_ARCHIVE_VERSION if _uses_advanced_tap(manifest) else 0,
                              NUMBERED_CLASS_ARCHIVE if _uses_numbered_unified_class(manifest) else 0,
                              UNIFIED_INTERNAL_CLASS_ARCHIVE if _uses_unified_internal_class(manifest) else 0,
                              UNIFIED_BORE_THREAD_ARCHIVE if _uses_unified_bore_thread_class(manifest) else 0,
                              UNIFIED_EXTERNAL_CLASS_ARCHIVE if _uses_unified_external_class(manifest) else 0,
                              MODELED_UNIFIED_CLASS_ARCHIVE if _uses_modeled_unified_class(manifest) else 0,
                              THREAD_CLASS_ARCHIVE if _uses_thread_class_profile(manifest) else 0,
                              _FLAT_SPIRAL_ARCHIVE_VERSION if _uses_flat_spiral(manifest) else 0,
                              _LINKED_COIL_ARCHIVE_VERSION if _uses_linked_coil(manifest) else 0,
                              _TRI_CORNER_ARCHIVE_VERSION if _uses_trihedral_corner(manifest) else 0,
                              _EXTENDED_LOFT_ARCHIVE_VERSION if _uses_extended_loft(manifest) else 0,
                              VARIABLE_AXIAL_ARCHIVE if any(VARIABLE_AXIAL_TIPS in args for args in _feature_records(manifest, 'loft')) else 0,
                              OFFSET_AXIAL_ARCHIVE if any(OFFSET_AXIAL_CENTERS in args for args in _feature_records(manifest, 'loft')) else 0,
                              ROTATED_AXIAL_ARCHIVE if any(ROTATED_AXIAL_SECTIONS in args for args in _feature_records(manifest, 'loft')) else 0,
                              POLYGON_POINT_ARCHIVE if any(POLYGON_POINT_TIPS in args for args in _feature_records(manifest, 'loft')) else 0,
                              ELLIPTICAL_DIRECTION_ARCHIVE if any(ELLIPTICAL_DIRECTION in args for args in _feature_records(manifest, 'loft')) else 0,
                              POLYGON_DIRECTION_ARCHIVE if _uses_polygon_direction(manifest) else 0,
                              POLYGON_WALL_ARCHIVE if _uses_polygon_wall_support(manifest) else 0,
                              ELLIPTICAL_BORE_ARCHIVE if any(ELLIPTICAL_DIRECTION_BORE in args for args in _feature_records(manifest, 'loft')) else 0,
                              ELLIPSE_PROFILE_ARCHIVE if _uses_concentric_profile_identity(manifest, ellipse=True) else 0,
                              _SPATIAL_PATTERN_ARCHIVE_VERSION if _uses_spatial_component_pattern(manifest) else 0,
                              _REVIEWED_PATTERN_COMPUTE_ARCHIVE_VERSION if _uses_reviewed_pattern_compute(manifest) else 0,
                              _PARALLEL_JOINT_ARCHIVE_VERSION if _uses_parallel_joints(manifest) else 0,
                              _PARALLEL_SHEET_ARCHIVE_VERSION if _uses_parallel_sheet(manifest) else 0,
                              _SERIAL_JOINT_ARCHIVE_VERSION if _uses_serial_joints(manifest) else 0,
                              _ASSEMBLY_POSE_PRESET_ARCHIVE_VERSION if _uses_assembly_pose_presets(manifest) else 0,
                              _JOINT_CONTACT_POLICY_ARCHIVE_VERSION if _uses_joint_contact_policy(manifest) else 0,
                              _CYLINDER_CONTACT_ARCHIVE_VERSION if _uses_cylinder_contact(manifest) else 0,
                              _ROUND_DRAFT_ARCHIVE_VERSION if _uses_round_draft(manifest) else 0,
                              _MULTI_SHELL_ARCHIVE_VERSION if _uses_multi_shell(manifest) else 0,
                              _GRID_PLANE_ARCHIVE_VERSION if _uses_grid_plane(manifest) else 0,
                              _NAMED_DISPLAY_ARCHIVE_VERSION if _uses_named_display(manifest) else 0,
                              _PANE_GRID_ARCHIVE_VERSION if _uses_pane_grids(manifest) else 0,
                              _OPPOSITE_RETURNS_ARCHIVE_VERSION if _uses_opposite_returns(manifest) else 0,
                              _INDEPENDENT_CORNER_ARCHIVE_VERSION if _uses_independent_corner(manifest) else 0,
                              _POSITIONED_BENDS_ARCHIVE_VERSION if _uses_positioned_bends(manifest) else 0)
    payload = json.dumps(manifest)
    if len(payload.encode('utf-8')) > MAX_ENTRY_BYTES:
        raise ValueError('The model and its parametric history exceed the snapshot size limit.')
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(prefix='.fluentcad-', suffix='.tmp', dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
        with zipfile.ZipFile(temporary, 'w', zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('manifest.json', payload)
            if current is not None:
                archive.writestr('current.brep', _write_shape(current))
            for mesh in meshes:
                archive.writestr(mesh.entry, mesh.geometry.pack())
                if mesh.face_groups:
                    archive.writestr(mesh_group_entry(mesh.identity), mesh.face_groups)
            for name, shapes in [('undo', undo), ('redo', redo)]:
                for i, shape in enumerate(shapes):
                    if shape is not None:
                        archive.writestr(f'{name}/{i}.brep', _write_shape(shape))
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def validate_display_name(name):
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 128 or any(ord(ch) < 32 for ch in name):
        raise ValueError('Enter a name of 1 to 128 characters.')
    return name.strip()


def validate_planes(planes):
    if not isinstance(planes, list) or len(planes) > 1000:
        raise ValueError('Invalid construction planes in snapshot.')
    result = []
    identities = set()
    for plane in planes:
        if not isinstance(plane, dict) or plane.get('base') not in ('XY', 'XZ', 'YZ', 'face'):
            raise ValueError('Invalid construction plane in snapshot.')
        offset = plane.get('offset')
        if type(offset) not in (int, float) or not math.isfinite(offset) or abs(offset) > 1000000:
            raise ValueError('Invalid construction plane offset in snapshot.')
        item = {'base': plane['base'], 'offset': float(offset)}
        if 'id' in plane:
            identity = plane['id']
            if (not isinstance(identity, str) or len(identity) != 16
                    or any(char not in '0123456789abcdef' for char in identity) or identity in identities):
                raise ValueError('Invalid construction plane identity.')
            identities.add(identity)
            item['id'] = identity
        if 'label' in plane:
            item['label'] = validate_display_name(plane['label'])
        if plane['base'] == 'face':
            for key in ('origin', 'normal'):
                vector = plane.get(key)
                if (not isinstance(vector, (list, tuple)) or len(vector) != 3 or
                        any(type(value) not in (int, float) or not math.isfinite(value) for value in vector)):
                    raise ValueError('Invalid construction plane coordinates in snapshot.')
                item[key] = [float(value) for value in vector]
            if sum(value * value for value in item['normal']) < 1e-18:
                raise ValueError('Invalid construction plane normal in snapshot.')
        result.append(item)
    return result


def validate_graph_history(history):
    if history is None:
        return {'undo': [], 'redo': []}
    if not isinstance(history, dict) or set(history) != {'undo', 'redo'}:
        raise ValueError('Invalid parametric history.')
    result = {}
    for key in ('undo', 'redo'):
        values = history[key]
        if not isinstance(values, list) or len(values) > MAX_GRAPH_HISTORY:
            raise ValueError('Invalid parametric history length.')
        result[key] = []
        graph = None
        for value in values:
            graph = FeatureGraph.from_data(value, previous=graph)
            result[key].append(graph.to_data())
    return result


def validate_sketch_draft(draft, *, previous=None):
    if (not isinstance(draft, dict) or set(draft) != {'graph', 'sketch_id', 'is_new'}
            or not isinstance(draft['sketch_id'], str) or type(draft['is_new']) is not bool):
        raise ValueError('Invalid sketch draft.')
    graph = FeatureGraph.from_data(draft['graph'], previous=previous)
    feature = next((item for item in graph.features if item.id == draft['sketch_id']), None)
    if feature is None or feature.kind != 'planar_sketch' or feature.id not in graph.results:
        raise ValueError('The recovered sketch draft is unavailable.')
    return graph, feature.id, draft['is_new']


def _uses_parallel_sheet(manifest):
    from UI.model.sheet_cross_bend_cut import CROSS_BEND_CUT
    from UI.model.sheet_parallel_bends import PARALLEL_BEND_KIND, PUNCH_LEG, PUNCH_OFFSET
    from UI.model.sheet_sketch_punch import CUT_PROFILES, CUT_SKETCH
    from UI.model.sheet_unfold import UNFOLD_HOLE_KIND, UNFOLD_KIND

    return (any(True for _ in _feature_records(manifest, PARALLEL_BEND_KIND))
            or any('selected_bends' in args for args in _feature_records(manifest, UNFOLD_KIND))
            or any({PUNCH_LEG, PUNCH_OFFSET, CUT_SKETCH, CUT_PROFILES, CROSS_BEND_CUT} & args.keys()
                   for args in _feature_records(manifest, UNFOLD_HOLE_KIND)))


def _uses_positioned_bends(manifest):
    from UI.model.sheet_parallel_bends import BEND_POSITIONS, PARALLEL_BEND_KIND

    return any(BEND_POSITIONS in args for args in _feature_records(manifest, PARALLEL_BEND_KIND))


def _uses_independent_corner(manifest):
    from UI.model.sheet_corner_relief import CORNER_BEND_SETTINGS, SHEET_CORNER_RELIEF_KIND

    return any(CORNER_BEND_SETTINGS in args for args in _feature_records(manifest, SHEET_CORNER_RELIEF_KIND))


def _uses_opposite_returns(manifest):
    from UI.model.sheet_parallel_bends import OPPOSITE_RETURN_KIND

    return any(True for _ in _feature_records(manifest, OPPOSITE_RETURN_KIND))


def _uses_pane_grids(manifest):
    view = manifest.get('view')
    if not isinstance(view, dict):
        return False

    def has_grids(layout):
        return isinstance(layout, dict) and 'pane_grids' in layout

    if has_grids(view.get('viewports')):
        return True
    named = view.get('named')
    return isinstance(named, dict) and any(isinstance(pose, dict)
        and isinstance(state := pose.get('view_state'), dict) and has_grids(state.get('viewports'))
        for pose in named.values())


def _uses_named_display(manifest):
    view = manifest.get('view')
    return (isinstance(view, dict) and isinstance(named := view.get('named'), dict)
            and any(isinstance(pose, dict) and 'view_state' in pose for pose in named.values()))


def _uses_grid_plane(manifest):
    from UI.model.layout_grid_plane import PLANE_FIELD

    view = manifest.get('view')
    return (isinstance(view, dict) and isinstance(grid := view.get('layout_grid'), dict)
            and PLANE_FIELD in grid)


def _uses_multi_shell(manifest):
    from UI.model.shell_operation import SHELL_TARGETS
    return any(SHELL_TARGETS in args for args in _feature_records(manifest, 'shell'))


def _uses_round_draft(manifest):
    from UI.model.round_draft import ROUND_DRAFT_FLAG
    return any(ROUND_DRAFT_FLAG in args or 'pull_axis' in args for args in _feature_records(manifest, 'draft'))


def _uses_cylinder_contact(manifest):
    from UI.model.component_contact import AXIAL_CYLINDER_SOLVER, CONTACT_SETTINGS_KIND
    return any(args.get('solver') == AXIAL_CYLINDER_SOLVER
               for args in _feature_records(manifest, CONTACT_SETTINGS_KIND))


def _uses_joint_contact_policy(manifest):
    from UI.model.component_contact import CONTACT_SETTINGS_KIND
    from UI.model.component_graph import ASSEMBLY_JOINT_KINDS

    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(steps := graph.get('features'), list):
            continue
        joint_seen = False
        for step in steps:
            if not isinstance(step, dict) or step.get('suppressed'):
                continue
            kind = step.get('kind')
            if isinstance(kind, str) and kind in ASSEMBLY_JOINT_KINDS:
                joint_seen = True
            elif joint_seen and kind == CONTACT_SETTINGS_KIND:
                return True
    return False


def _uses_assembly_pose_presets(manifest):
    from UI.model.assembly_pose_preset import POSE_PRESET_KIND
    return any(True for _ in _feature_records(manifest, POSE_PRESET_KIND))


def _uses_serial_joints(manifest):
    from UI.model.serial_joint import SERIAL_JOINT_KINDS, SERIAL_PARENT

    return any(SERIAL_PARENT in args for kind in SERIAL_JOINT_KINDS
               for args in _feature_records(manifest, kind))


def _uses_parallel_joints(manifest):
    from UI.model.rigid_joint import MOTION_LINK_KIND, SCALAR_MOTION_KINDS, SHARED_STATIONARY

    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        kinds = [row.get('kind') for row in graph['features'] if isinstance(row, dict)]
        if (any(kinds.count(kind) > 1 for kind in SCALAR_MOTION_KINDS) or kinds.count(MOTION_LINK_KIND) > 1
                or sum(kind in SCALAR_MOTION_KINDS for kind in kinds if isinstance(kind, str)) > 2):
            return True
    return (any('joint_kind' in args for args in _feature_records(manifest, MOTION_LINK_KIND))
            or any(SHARED_STATIONARY in args for kind in SCALAR_MOTION_KINDS
                   for args in _feature_records(manifest, kind)))


def _uses_scalar_motion_links(manifest):
    from UI.model.rigid_joint import MOTION_LINK_KIND, SCALAR_MOTION_KINDS

    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        kinds = [row.get('kind') for row in graph['features'] if isinstance(row, dict)]
        if MOTION_LINK_KIND in kinds or sum(kind in SCALAR_MOTION_KINDS for kind in kinds if isinstance(kind, str)) > 1:
            return True
    return False


def _uses_joint_symbols(manifest):
    visibility = manifest.get('visibility')
    return isinstance(visibility, dict) and 'visible_joint_symbols' in visibility


def validate_visibility(value):
    if value is None:
        return {'hidden_bodies': [], 'visible_planes': [], 'visible_sketch': None, 'hidden_body_refs': []}
    required = {'hidden_bodies', 'visible_planes', 'visible_sketch'}
    optional = {'visible_sketches', 'hidden_body_refs', 'hidden_body_ids', 'body_labels', 'origin_labels',
                'visible_datum_planes', 'visible_origin_planes', 'hidden_components', 'visible_joint_symbols'}
    if not isinstance(value, dict) or not required <= set(value) or set(value) - required - optional:
        raise ValueError('Invalid visibility settings.')
    for key in ('hidden_bodies', 'visible_planes'):
        if not isinstance(value[key], list) or len(value[key]) > 1000 or any(type(x) is not int or x < 0 or x > 999 for x in value[key]):
            raise ValueError('Invalid visibility settings.')
    sketch = value['visible_sketch']
    if sketch is not None and (not isinstance(sketch, str) or len(sketch) > 128):
        raise ValueError('Invalid visibility settings.')
    from UI.model.body_visibility import validate_body_reference
    refs = value.get('hidden_body_refs', [])
    if not isinstance(refs, list) or len(refs) > 1000:
        raise ValueError('Invalid visibility settings.')
    result = {'hidden_bodies': sorted(set(value['hidden_bodies'])),
              'visible_planes': sorted(set(value['visible_planes'])), 'visible_sketch': sketch}
    for key in ('visible_sketches', 'visible_datum_planes', 'hidden_components', 'visible_joint_symbols'):
        if key in value:
            ids = value[key]
            if (not isinstance(ids, list) or len(ids) > 1000
                    or any(not isinstance(item, str) or not 1 <= len(item) <= 128 for item in ids)):
                raise ValueError('Invalid visibility settings.')
            if ids or key != 'visible_joint_symbols':
                result[key] = list(dict.fromkeys(ids))
    if 'hidden_body_refs' in value:
        result['hidden_body_refs'] = [validate_body_reference(ref) for ref in refs]
    if 'hidden_body_ids' in value:
        ids = value['hidden_body_ids']
        if not isinstance(ids, list) or len(ids) > 1000 or any(not isinstance(item, str) or not item or len(item) > 4096 for item in ids):
            raise ValueError('Invalid visibility settings.')
        result['hidden_body_ids'] = list(dict.fromkeys(ids))
    if 'body_labels' in value:
        labels = value['body_labels']
        if not isinstance(labels, list) or len(labels) > 1000:
            raise ValueError('Invalid body names.')
        result['body_labels'] = []
        for entry in labels:
            if not isinstance(entry, dict) or set(entry) not in ({'name', 'id'}, {'name', 'reference'}):
                raise ValueError('Invalid body name.')
            name = validate_display_name(entry['name'])
            if 'id' in entry:
                identity = entry['id']
                if not isinstance(identity, str) or not 1 <= len(identity) <= 4096:
                    raise ValueError('Invalid body identity.')
                result['body_labels'].append({'id': identity, 'name': name})
            else:
                result['body_labels'].append({'reference': validate_body_reference(entry['reference']), 'name': name})
    if 'origin_labels' in value:
        labels = value['origin_labels']
        if not isinstance(labels, dict) or set(labels) - {'XY', 'XZ', 'YZ'}:
            raise ValueError('Invalid origin plane names.')
        result['origin_labels'] = {axis: validate_display_name(name) for axis, name in labels.items()}
    if 'visible_origin_planes' in value:
        axes = value['visible_origin_planes']
        if not isinstance(axes, list) or len(axes) > 3 or any(axis not in ('XY', 'XZ', 'YZ') for axis in axes):
            raise ValueError('Invalid origin plane visibility.')
        result['visible_origin_planes'] = list(dict.fromkeys(axes))
    return result


def _has_face_pattern_manifest(manifest):
    view = manifest.get('view')
    entries = view.get('face_appearances') if isinstance(view, dict) else None
    return isinstance(entries, list) and any(isinstance(entry, dict) and 'pattern' in entry for entry in entries)


@contextmanager
def _snapshot_archive(path, *, manifest_limit=MAX_ENTRY_BYTES):
    try:
        with zipfile.ZipFile(path, 'r') as archive:
            entries = archive.infolist()
            if (len(entries) > 2 * MAX_HISTORY + 2 + 2 * MAX_MESHES or
                    sum(entry.file_size for entry in entries) > MAX_TOTAL_BYTES or
                    len({entry.filename for entry in entries}) != len(entries)):
                raise ValueError('Snapshot archive is too large or contains duplicate entries.')

            def read(name):
                info = archive.getinfo(name)
                if info.file_size > MAX_ENTRY_BYTES:
                    raise ValueError('Snapshot entry is too large.')
                return archive.read(info)

            if archive.getinfo('manifest.json').file_size > manifest_limit:
                raise ValueError('The project metadata exceeds the preview limit.')
            manifest = json.loads(read('manifest.json'))
            if (not isinstance(manifest, dict) or manifest.get('format') != 'FluentCAD-solid-snapshot'
                    or type(manifest.get('version')) is not int or manifest['version'] not in (*range(1, 80), FACETED_SURFACE_ARCHIVE, *_FORM_ARCHIVE_VERSIONS, *_PROJECTION_ARCHIVE_VERSIONS,
                                                                         ROUND_FACE_RELINK_ARCHIVE, ROUND_FACE_SUPPORT_ARCHIVE, ROUND_FACE_MULTI_ARCHIVE, EMBEDDED_PIPE_ARCHIVE, FIXED_SECTION_PIPE_ARCHIVE, STOCKED_FIXED_SECTION_PIPE_ARCHIVE, NATIVE_BEZIER_PIPE_ARCHIVE, NATIVE_C1_PIPE_ARCHIVE, NATIVE_PERIODIC_TRIM_PIPE_ARCHIVE, NATIVE_CLOSED_SPLINE_PIPE_ARCHIVE, NATIVE_PARABOLA_PIPE_ARCHIVE, NATIVE_HYPERBOLA_PIPE_ARCHIVE, CYLINDER_SPLINE_RIM_PIPE_ARCHIVE, EXACT_ORTHOGRAPHIC_CONIC_ARCHIVE, EXACT_ORTHOGRAPHIC_SPLINE_ARCHIVE, EXACT_ORTHOGRAPHIC_PERIODIC_ARCHIVE, EXACT_ORTHOGRAPHIC_PERIODIC_SPAN_ARCHIVE, BREP_BLEND_ENDS_ARCHIVE, ORTHOGRAPHIC_CONIC_SHADOW_ARCHIVE, *_CONSTRUCTION_ARCHIVE_VERSIONS, *_SURFACE_ARCHIVE_VERSIONS, SPLINE_SURFACE_EXTRUDE_ARCHIVE, SPLINE_SURFACE_REVOLVE_ARCHIVE, SURFACE_EXTRUDE_CHAIN_ARCHIVE, SURFACE_EXTRUDE_EXTENT_ARCHIVE, EXTRUDE_TO_OBJECT_ARCHIVE, EXTRUDE_TO_ANGLED_OBJECT_ARCHIVE, EXTRUDE_TO_RULED_TARGET_ARCHIVE, EXTRUDE_TO_SOLID_TARGET_ARCHIVE, SURFACE_EXTRUDE_OFFSET_ARCHIVE,
                                                                         *_SHEET_ARCHIVE_VERSIONS, *_LEGACY_RELIEF_ARCHIVE_VERSIONS,
                                                                         *_DRAWING_ARCHIVE_VERSIONS, *_LEGACY_DRAWING_ARCHIVE_VERSIONS,
                                                                         _GROUND_ARCHIVE_VERSION,
                                                                         MOVE_AXIAL_CAPS_ARCHIVE,
                                                                         MOVE_PRISMATIC_ENDS_ARCHIVE,
                                                                         MOVE_ROUND_ENDS_ARCHIVE,
                                                                         MOVE_MIXED_ENDS_ARCHIVE,
                                                                         CENTRAL_CONIC_SPHERE_SPLIT_VERSION,
                                                                         TRIMMED_CONIC_SPHERE_SPLIT_VERSION,
                                                                         PLANAR_NATIVE_CONIC_SPLIT_VERSION,
                                                                         COMPLETE_SURFACE_SPLIT_VERSION,
                                                                         RADIAL_REFERENCE_DISPLAY_ARCHIVE, ODD_POLYGON_DIAMETER_ARCHIVE, ANGULAR_LABEL_RADIUS_ARCHIVE, ANGULAR_ADJACENT_ARCHIVE,
                                                                         _MEAN_CURVATURE_ARCHIVE_VERSION,
                                                                         _ASSEMBLY_ARCHIVE_VERSION,
                                                                         _NESTED_ASSEMBLY_ARCHIVE_VERSION,
                                                                         _MATERIAL_COLOR_ARCHIVE_VERSION,
                                                                         _FACE_IMAGE_ARCHIVE_VERSION,
                                                                         CYLINDER_PATTERN_ARCHIVE_VERSION,
                                                                         SECTION_SUPPORT_ARCHIVE_VERSION,
                                                                         ROUND_PATTERN_ARCHIVE_VERSION,
                                                                         TORUS_SURFACE_ARCHIVE_VERSION,
                                                                         PLACED_PRIMITIVE_ARCHIVE,
                                                                         MIXED_RULE_ARCHIVE, EXTENDED_ROUND_SPLIT_VERSION,
                                                                         NATIVE_EDGE_SPLIT_VERSION, CLIP_PLANAR_SPLIT_VERSION,
                                                                         MIXED_BATCH_VERSION, SPLIT_FACE_GROUPS_VERSION,
                                                                         CLIP_AXIAL_SPLIT_VERSION, HEAL_BLIND_POCKETS_VERSION, HEAL_NATIVE_THROUGH_ARCHIVE, HEAL_CURVED_THROUGH_ARCHIVE, MOVE_NATIVE_THROUGH_ARCHIVE, MOVE_NATIVE_THROUGH_GROUPS_ARCHIVE, NATIVE_THROUGH_ROTATION_ARCHIVE, NATIVE_THROUGH_CURVED_MOVE_ARCHIVE,
                                                                         TILTED_CAP_REPLACEMENT_VERSION, COMBINE_BODY_BATCH_VERSION,
                                                                         BOUNDARY_ANALYTIC_VERSION, COMBINE_BODY_GROUPS_VERSION,
                                                                         BOUNDARY_TOOL_OPTIONS_VERSION, SHELL_FACE_WALLS_VERSION,
                                                                         MOVE_FACE_GROUPS_VERSION, DUAL_CAP_REPLACEMENT_VERSION,
                                                                         MOVE_OPENING_GROUPS_VERSION, MOVE_BLIND_POCKETS_ARCHIVE, MOVE_BLIND_POCKET_GROUPS_ARCHIVE, MOVE_CURVED_BLIND_ARCHIVE, MOVE_CURVED_BLIND_GROUPS_ARCHIVE, NATIVE_SPLIT_REVIEW_VERSION, NATIVE_BATCH_SPLINE_RANGE_VERSION, NATIVE_BATCH_GENERATED_EXTENT_VERSION, HINGED_SPLIT_ARCHIVE, HINGED_SINGLE_ARCHIVE,
                                                                         PRISMATIC_SIDE_WALLS_VERSION, TAPERED_FULL_ROUND_VERSION,
                                                                         DRAFT_FACE_ANGLES_VERSION, ROUND_SHELL_WALLS_VERSION,
                                                                         ROUND_PAIR_ANGLES_VERSION, BOUNDARY_FILL_GROUPS_VERSION,
                                                                         HEAL_CURVED_MOUTHS_VERSION, HEAL_PARTITIONED_MOUTHS_ARCHIVE, SPLIT_FACE_TOOL_OPTIONS_VERSION,
                                                                         ADVANCED_SOLID_OFFSETS_VERSION, CONE_VECTOR_SPLIT_VERSION, CLOSEST_ROUND_CURVES_SPLIT_VERSION, MERIDIAN_SPLINE_SPLIT_VERSION, EQUATORIAL_SPLINE_SPLIT_VERSION, FACE_MIXED_SEEDS_ARCHIVE, MIXED_FACE_MIRROR_ARCHIVE, MODELED_TAPER_TAP_ARCHIVE, MODELED_TAPER_SINK_ARCHIVE, CURVED_RAIL_SCALE_ARCHIVE, SYNCHRONIZED_CURVED_RAIL_ARCHIVE, ROUND_GUIDE_PATH_ARCHIVE, INTERIOR_GUIDE_ARCHIVE, INDEPENDENT_GUIDE_ARCHIVE, ISO_GUIDE_PATH_ARCHIVE, DIRECT_DOCUMENT_ARCHIVE, COMPONENT_EXTRUDE_ARCHIVE, OWNED_EXTRUDE_PROFILES_ARCHIVE, COMPONENT_REVOLVE_ARCHIVE, COMPONENT_LOFT_ARCHIVE, COMPONENT_SWEEP_ARCHIVE, COMPONENT_PIPE_ARCHIVE, COMPONENT_COIL_ARCHIVE, GENERATED_SPLIT_ARCHIVE, HOLED_SPLINE_SPLIT_ARCHIVE, GENERATED_VECTOR_SPLIT_ARCHIVE, SPLINE_ISO_SPLIT_ARCHIVE, RATIONAL_SPLINE_SPLIT_ARCHIVE, WEIGHTED_SPLINE_SPLIT_ARCHIVE, CONIC_SPLINE_SPLIT_ARCHIVE, CONIC_SPLINE_OPENINGS_ARCHIVE, CURVES_SPLINE_OPENINGS_ARCHIVE, COMPONENT_DATUM_ARCHIVE, STEPPED_ROUND_ARCHIVE, SPATIAL_COORDINATE_LINK_ARCHIVE, CYLINDRICAL_BORE_CAP_OFFSET_ARCHIVE, CYLINDRICAL_PASSAGE_OFFSET_ARCHIVE, TAPERED_PASSAGE_OFFSET_ARCHIVE, TAPERED_PASSAGE_REPLACEMENT_ARCHIVE, TAPERED_PASSAGE_WALL_OFFSET_ARCHIVE, TAPERED_PASSAGE_WALL_REPLACEMENT_ARCHIVE, TAPERED_PASSAGE_STOCK_MOVE_ARCHIVE, STEPPED_ROUND_REPLACEMENT_ARCHIVE, SPHERICAL_BAND_TRANSITION_ARCHIVE, SPLINE_CAP_REPLACEMENT_ARCHIVE, ROUND_PRISMATIC_CAP_ARCHIVE, PRESERVED_EXTERNAL_ARCHIVE, COMPONENT_COMBINE_ARCHIVE, COMPONENT_COMBINE_MULTI_ARCHIVE, COMPONENT_SPLIT_ARCHIVE, COMPONENT_SPLIT_PLANES_ARCHIVE, COMPONENT_SPLIT_FACE_ARCHIVE,
                                                                         CONE_VECTOR_LINK_VERSION, HEAL_ADVANCED_PARTITIONS_VERSION,
                                                                         DESIGN_INTENT_ARCHIVE_VERSION,
                                                                         COMPONENT_OPACITY_ARCHIVE_VERSION,
                                                                         COMPONENT_ORIGIN_ARCHIVE_VERSION,
                                                                         COMPONENT_SKETCH_ARCHIVE_VERSION,
                                                                         ORIENTED_VIEWCUBE_ARCHIVE_VERSION,
                                                                         SHELL_REGION_SET_ARCHIVE_VERSION, LOFT_SHELL_REGION_ARCHIVE, EXTRUSION_SHELL_REGION_ARCHIVE,
                                                                         MESH_ATTACHMENT_ARCHIVE_VERSION,
                                                                         MIXED_FIT_HANDLES_ARCHIVE, PERIODIC_FIT_TANGENTS_ARCHIVE, PERIODIC_FIT_CURVATURES_ARCHIVE,
                                                                         MESH_COMPONENT_POSE_ARCHIVE,
                                                                         ORIGIN_WITNESS_ARCHIVE, LINKED_ORIGIN_ARCHIVE,
                                                                         NESTED_ORIGIN_ARCHIVE, SHARED_ROOT_ORIGIN_ARCHIVE,
                                                                         ORIGIN_PLACEMENT_REVIEW_ARCHIVE,
                                                                         NESTED_COMPONENT_DATUM_ARCHIVE,
                                                                         CIRCULAR_CHORD_ARCHIVE,
                                                                         ARC_RADIUS_ARCHIVE,NATIVE_RADIUS_ARCHIVE,NATIVE_CHORD_ARCHIVE,RATIONAL_RADIUS_ARCHIVE,CLOSED_POLYGON_RING_ARCHIVE,CLOSED_POLYGON_BORE_ARCHIVE,CLOSED_POLYGON_CORNERS_ARCHIVE,CLOSED_POLYGON_RESAMPLE_ARCHIVE,CLOSED_POLYGON_MULTI_BORE_ARCHIVE,ELLIPTICAL_POLYGON_RING_ARCHIVE,ELLIPTICAL_POLYGON_CORRESPONDENCE_ARCHIVE,ELLIPTICAL_POLYGON_BORE_ARCHIVE,ELLIPTICAL_POLYGON_COMBINED_ARCHIVE,NATIVE_LOFT_BORE_ARCHIVE,NATIVE_OPEN_LOFT_BORE_ARCHIVE,*MODE_ARCHIVES,
                                                                         CIRCULAR_CHAMFER_ARCHIVE,
                                                                         EXTENDED_ROUND_ARCHIVE,
                                                                         THREAD_STATION_ARCHIVE,
                                                                         THREAD_SET_ARCHIVE,
                                                                         PLANAR_HOLE_LIMIT_ARCHIVE,
                                                                         HOLE_RIMS_ARCHIVE,
                                                                         ROUND_HOLE_LIMIT_ARCHIVE,
                                                                         HOLE_REFERENCE_ARCHIVE,
                                                                         MODEL_GUIDE_ARCHIVE, CIRCULAR_CHAIN_ARCHIVE, SPATIAL_RAIL_ROTATION_ARCHIVE, PLANAR_NORMAL_RAIL_ARCHIVE, CLOSED_CIRCULAR_RAIL_ARCHIVE,
                                                                         EXACT_PARALLEL_ARCHIVE,EXACT_PARALLEL_TWIST_ARCHIVE,
                                                                         EXACT_PARALLEL_TAPER_ARCHIVE,
                                                                         POLYGON_PARALLEL_TAPER_ARCHIVE,
                                                                         ROTARY_SECTOR_ARCHIVE,
                                                                         MATERIAL_IDENTITY_ARCHIVE,
                                                                         _SOLID_SWEEP_ARCHIVE_VERSION,
                                                                         TRANSLATION_ARCHIVE,
                                                                         DERIVE_PARAMETER_ARCHIVE,
                                                                         _FULL_REVOLUTION_ARCHIVE_VERSION,
                                                                         _MODEL_SWEEP_CHAIN_ARCHIVE_VERSION,
                                                                         _RULED_SURFACE_LOFT_ARCHIVE_VERSION,
                                                                         _MERIDIAN_SWEEP_ARCHIVE_VERSION,
                                                                         _RAIL_PREFIX_ARCHIVE_VERSION,
                                                                         _SURFACE_FRACTION_ARCHIVE_VERSION,
                                                                         _ROUND_FACE_EDIT_ARCHIVE_VERSION,
                                                                         _EXACT_FACE_OFFSET_ARCHIVE_VERSION,
                                                                         _MULTI_PLANE_SPLIT_ARCHIVE_VERSION,
                                                                         _ADVANCED_TAP_ARCHIVE_VERSION, UNIFIED_INTERNAL_CLASS_ARCHIVE, UNIFIED_EXTERNAL_CLASS_ARCHIVE, UNIFIED_BORE_THREAD_ARCHIVE, NUMBERED_CLASS_ARCHIVE, MODELED_UNIFIED_CLASS_ARCHIVE,
                                                                         THREAD_CLASS_ARCHIVE,
                                                                         _FLAT_SPIRAL_ARCHIVE_VERSION,
                                                                         _LINKED_COIL_ARCHIVE_VERSION,
                                                                         _TRI_CORNER_ARCHIVE_VERSION,
                                                                         _EXTENDED_LOFT_ARCHIVE_VERSION,
                                                                         VARIABLE_AXIAL_ARCHIVE,
                                                                         OFFSET_AXIAL_ARCHIVE,
                                                                         ROTATED_AXIAL_ARCHIVE,
                                                                         POLYGON_POINT_ARCHIVE,
                                                                         ELLIPTICAL_DIRECTION_ARCHIVE, POLYGON_DIRECTION_ARCHIVE, POLYGON_WALL_ARCHIVE,
                                                                         ELLIPTICAL_BORE_ARCHIVE,
                                                                         ELLIPSE_PROFILE_ARCHIVE,
                                                                         _SPATIAL_PATTERN_ARCHIVE_VERSION,
                                                                         _REVIEWED_PATTERN_COMPUTE_ARCHIVE_VERSION,
                                                                         _PARALLEL_JOINT_ARCHIVE_VERSION,
                                                                         _PARALLEL_SHEET_ARCHIVE_VERSION,
                                                                         _SERIAL_JOINT_ARCHIVE_VERSION,
                                                                         _ASSEMBLY_POSE_PRESET_ARCHIVE_VERSION,
                                                                         _JOINT_CONTACT_POLICY_ARCHIVE_VERSION,
                                                                         _CYLINDER_CONTACT_ARCHIVE_VERSION,
                                                                         _ROUND_DRAFT_ARCHIVE_VERSION,
                                                                         _MULTI_SHELL_ARCHIVE_VERSION,
                                                                         _GRID_PLANE_ARCHIVE_VERSION,
                                                                         _NAMED_DISPLAY_ARCHIVE_VERSION,
                                                                         _PANE_GRID_ARCHIVE_VERSION,
                                                                         _OPPOSITE_RETURNS_ARCHIVE_VERSION,
                                                                         _INDEPENDENT_CORNER_ARCHIVE_VERSION,
                                                                         _POSITIONED_BENDS_ARCHIVE_VERSION,
                                                                         _OFFSET_FACE_SETS_ARCHIVE_VERSION,
                                                                         _MIXED_SPLIT_ARCHIVE_VERSION,
                                                                         _PROJECTED_FACE_SPLIT_ARCHIVE_VERSION,
                                                                         _REFERENCED_MOVE_ARCHIVE_VERSION,
                                                                         _REFERENCED_SCALE_ARCHIVE_VERSION,
                                                                         _COORDINATED_FACE_ARCHIVE_VERSION,
                                                                         _ROUND_SURFACE_ARCHIVE_VERSION,
                                                                         _TANGENT_RELATIONSHIP_ARCHIVE_VERSION,
                                                                         *_LEGACY_SOLID_SWEEP_ARCHIVES,
                                                                         *_LEGACY_NESTED_ASSEMBLY_ARCHIVES)):
                raise ValueError('Unsupported model snapshot format or version.')
            version = manifest['version']
            angular_label_radius = _uses_angular_label_radius(manifest)
            if (version <= ANGULAR_LABEL_RADIUS_ARCHIVE
                    and angular_label_radius != (version == ANGULAR_LABEL_RADIUS_ARCHIVE)):
                raise ValueError('Invalid centered angular label radius archive version.')
            if (version <= ANGULAR_ADJACENT_ARCHIVE
                    and _uses_adjacent_angular_label(manifest) != (version == ANGULAR_ADJACENT_ARCHIVE)):
                raise ValueError('Invalid supplementary angular label archive version.')
            uses_faceted_surface=has_component_manifest(manifest,(FACETED_SURFACE_KIND,))
            if version<=FACETED_SURFACE_ARCHIVE and uses_faceted_surface!=(version==FACETED_SURFACE_ARCHIVE):
                raise ValueError('Invalid native faceted sheet archive version.')
            if (version <= ORIGIN_PLACEMENT_REVIEW_ARCHIVE and
                    _uses_origin_placement_review(manifest) != (version == ORIGIN_PLACEMENT_REVIEW_ARCHIVE)):
                raise ValueError('Invalid component origin placement review archive version.')
            if (version <= SHARED_ROOT_ORIGIN_ARCHIVE
                    and _uses_witnessed_origin_links(manifest, SHARED_ROOT_ORIGIN_WITNESS)
                    != (version == SHARED_ROOT_ORIGIN_ARCHIVE)):
                raise ValueError('Invalid original occurrence origin projection archive version.')
            if (version <= NESTED_ORIGIN_ARCHIVE
                    and _uses_witnessed_origin_links(manifest, NESTED_ORIGIN_WITNESS) != (version == NESTED_ORIGIN_ARCHIVE)):
                raise ValueError('Invalid nested occurrence origin projection archive version.')
            if (version <= LINKED_ORIGIN_ARCHIVE
                    and _uses_witnessed_origin_links(manifest, LINKED_ORIGIN_WITNESS) != (version == LINKED_ORIGIN_ARCHIVE)):
                raise ValueError('Invalid linked occurrence origin projection archive version.')
            if (version <= ORIGIN_WITNESS_ARCHIVE
                    and _uses_witnessed_origin_links(manifest) != (version == ORIGIN_WITNESS_ARCHIVE)):
                raise ValueError('Invalid occurrence frame projection archive version.')
            if (version <= MESH_COMPONENT_POSE_ARCHIVE
                    and has_component_manifest(manifest, (MESH_COMPONENT_POSE,)) != (version == MESH_COMPONENT_POSE_ARCHIVE)):
                raise ValueError('Invalid native mesh component position archive version.')
            if (version <= SURFACE_EXTRUDE_OFFSET_ARCHIVE
                    and _uses_offset_surface_extrude(manifest) != (version == SURFACE_EXTRUDE_OFFSET_ARCHIVE)):
                raise ValueError('Unsupported offset-start Surface Extrude archive.')
            if (version <= EXTRUDE_TO_SOLID_TARGET_ARCHIVE
                    and _uses_solid_face_surface_extrude(manifest) != (version == EXTRUDE_TO_SOLID_TARGET_ARCHIVE)):
                raise ValueError('Unsupported solid-face Surface Extrude target archive.')
            if (version <= EXTRUDE_TO_RULED_TARGET_ARCHIVE
                    and _uses_ruled_surface_extrude(manifest) != (version == EXTRUDE_TO_RULED_TARGET_ARCHIVE)):
                raise ValueError('Unsupported ruled Surface Extrude target archive.')
            if (version <= EXTRUDE_TO_ANGLED_OBJECT_ARCHIVE
                    and _uses_angled_surface_extrude(manifest) != (version == EXTRUDE_TO_ANGLED_OBJECT_ARCHIVE)):
                raise ValueError('Unsupported angled Surface Extrude target archive.')
            if (version <= EXTRUDE_TO_OBJECT_ARCHIVE
                    and _uses_object_surface_extrude(manifest) != (version == EXTRUDE_TO_OBJECT_ARCHIVE)):
                raise ValueError('Unsupported Surface Extrude target archive.')
            if (version <= SURFACE_EXTRUDE_EXTENT_ARCHIVE
                    and _uses_surface_extrude_extent(manifest) != (version == SURFACE_EXTRUDE_EXTENT_ARCHIVE)):
                raise ValueError('Unsupported Surface Extrude extent archive.')
            if (version <= SURFACE_EXTRUDE_CHAIN_ARCHIVE
                    and _uses_surface_extrude_chain(manifest) != (version == SURFACE_EXTRUDE_CHAIN_ARCHIVE)):
                raise ValueError('Unsupported Surface Extrude chain archive.')
            if (version <= SPLINE_SURFACE_REVOLVE_ARCHIVE
                    and _uses_spline_surface_revolve(manifest) != (version == SPLINE_SURFACE_REVOLVE_ARCHIVE)):
                raise ValueError('Unsupported spline Surface Revolve archive.')
            if version <= FORM_PLANE_LOCAL_CROSS_ARCHIVE and any(
                    FORM_PLANE_LOCAL_CROSS in args for args in _feature_records(manifest, 'form_plane')
            ) != (version == FORM_PLANE_LOCAL_CROSS_ARCHIVE):
                raise ValueError('Unsupported local crossing Form Plane archive version.')
            if version <= FORM_PLANE_LOCAL_COLUMN_ARCHIVE and any(
                    FORM_PLANE_LOCAL_COLUMN in args for args in _feature_records(manifest, 'form_plane')
            ) != (version == FORM_PLANE_LOCAL_COLUMN_ARCHIVE):
                raise ValueError('Unsupported local V-column Form Plane archive version.')
            if version < FORM_PLANE_WEIGHTED_POINT_ARCHIVE and any(
                    weighted_form_plane_archive(args) > version for args in _feature_records(manifest, 'form_plane')):
                raise ValueError('Unsupported weighted Form Plane archive version.')
            if version < SHARED_WEIGHTED_ARCHIVE and any(
                    SHARED_WEIGHTED_CAGE in args for args in _feature_records(manifest, 'form_box')):
                raise ValueError('Unsupported weighted shared cage Form archive version.')
            if version < SHARED_CROSSED_LOCAL_CREASE_ARCHIVE and any(
                    SHARED_CROSSED_LOCAL_CREASES in args for args in _feature_records(manifest, 'form_box')):
                raise ValueError('Unsupported crossed local crease Form archive version.')
            if version < SHARED_PAIRED_LOCAL_CREASE_ARCHIVE and any(
                    SHARED_PAIRED_LOCAL_CREASES in args for args in _feature_records(manifest, 'form_box')):
                raise ValueError('Unsupported paired local crease Form archive version.')
            if version < SHARED_LOCAL_CREASE_ARCHIVE and any(
                    SHARED_LOCAL_CREASE in args for args in _feature_records(manifest, 'form_box')):
                raise ValueError('Unsupported bounded local crease Form archive version.')
            if version < SHARED_CROSSED_CREASE_ARCHIVE and any(
                    SHARED_CROSSED_CREASES in args for args in _feature_records(manifest, 'form_box')):
                raise ValueError('Unsupported crossed shared crease Form archive version.')
            if version < SHARED_PARALLEL_CREASE_ARCHIVE and any(
                    SHARED_PARALLEL_CREASES in args for args in _feature_records(manifest, 'form_box')):
                raise ValueError('Unsupported parallel shared crease Form archive version.')
            if version < SHARED_CREASE_ARCHIVE and any(
                    SHARED_CREASE_CAGE in args for args in _feature_records(manifest, 'form_box')):
                raise ValueError('Unsupported shared crease Form archive version.')
            construction_version = _sketch_construction_archive_version(manifest)
            if version < CLOSED_SOLID_CHAIN_ARCHIVE and construction_version == CLOSED_SOLID_CHAIN_ARCHIVE:
                raise ValueError('Unsupported closed solid chain construction archive.')
            if version < CLOSED_MIXED_ARCHIVE and construction_version == CLOSED_MIXED_ARCHIVE:
                raise ValueError('Unsupported closed sketch chain construction archive.')
            if version < CLOSED_FIT_ARCHIVE and construction_version == CLOSED_FIT_ARCHIVE:
                raise ValueError('Unsupported closed fit path construction archive.')
            if version < CLOSED_SPLINE_ARCHIVE and construction_version == CLOSED_SPLINE_ARCHIVE:
                raise ValueError('Unsupported closed spline path construction archive.')
            if version < CLOSED_PATH_PLANE_ARCHIVE and construction_version == CLOSED_PATH_PLANE_ARCHIVE:
                raise ValueError('Unsupported closed conic path plane archive.')
            if version < CLOSED_PATH_POINT_ARCHIVE and construction_version == CLOSED_PATH_POINT_ARCHIVE:
                raise ValueError('Unsupported closed conic path point archive.')
            if version < CONIC_FACE_CENTER_ARCHIVE and construction_version == CONIC_FACE_CENTER_ARCHIVE:
                raise ValueError('Unsupported native conic face center archive.')
            if version < CONIC_CENTER_ARCHIVE and construction_version == CONIC_CENTER_ARCHIVE:
                raise ValueError('Unsupported native conic edge center archive.')
            if version < EXTENDED_ARC_LINE_ARCHIVE and construction_version == EXTENDED_ARC_LINE_ARCHIVE:
                raise ValueError('Unsupported extended arc and finite straight-edge point archive.')
            if version < EXTENDED_LINE_CONIC_ARCHIVE and construction_version == EXTENDED_LINE_CONIC_ARCHIVE:
                raise ValueError('Unsupported extended straight and finite conic point archive.')
            if version < EXTENDED_LINE_POINT_ARCHIVE and construction_version == EXTENDED_LINE_POINT_ARCHIVE:
                raise ValueError('Unsupported extended straight-edge point archive.')
            if version < CONIC_SPLINE_POINT_ARCHIVE and construction_version == CONIC_SPLINE_POINT_ARCHIVE:
                raise ValueError('Unsupported native conic-spline point archive.')
            if version < LINE_SPLINE_POINT_ARCHIVE and construction_version == LINE_SPLINE_POINT_ARCHIVE:
                raise ValueError('Unsupported native straight-spline point archive.')
            if version < SPLINE_POINT_ARCHIVE and construction_version == SPLINE_POINT_ARCHIVE:
                raise ValueError('Unsupported native spline edge-plane point archive.')
            if version < SPLINE_NORMAL_ARCHIVE and construction_version == SPLINE_NORMAL_ARCHIVE:
                raise ValueError('Unsupported native spline normal axis archive.')
            if (version <= SPATIAL_COORDINATE_LINK_ARCHIVE
                    and _uses_spatial_coordinate_links(manifest) != (version == SPATIAL_COORDINATE_LINK_ARCHIVE)):
                raise ValueError('Unsupported linked 3D coordinates archive.')
            if (version <= CYLINDRICAL_BORE_CAP_OFFSET_ARCHIVE
                    and _uses_cylindrical_bore_cap_offset(manifest) != (version == CYLINDRICAL_BORE_CAP_OFFSET_ARCHIVE)):
                raise ValueError('Unsupported exact cylindrical bore-and-cap offset archive.')
            if (version <= CYLINDRICAL_PASSAGE_OFFSET_ARCHIVE
                    and _uses_cylindrical_passage_offset(manifest) != (version == CYLINDRICAL_PASSAGE_OFFSET_ARCHIVE)):
                raise ValueError('Unsupported exact cylindrical passage offset archive.')
            if (version <= EXACT_WEIGHTED_SPLINE_SPLINE_ARCHIVE
                    and any(has_sketch_surface_projection_manifest(manifest, mode)
                            for mode in WEIGHTED_SPLINE_SPLINE_MODES)
                    != (version == EXACT_WEIGHTED_SPLINE_SPLINE_ARCHIVE)):
                raise ValueError('Unsupported weighted native spline-pair archive.')
            if (version <= EXACT_SPLINE_SPLINE_MIXED_ARCHIVE
                    and has_sketch_surface_projection_manifest(manifest, EXACT_SPLINE_SPLINE_MIXED)
                    != (version == EXACT_SPLINE_SPLINE_MIXED_ARCHIVE)):
                raise ValueError('Unsupported mixed-axis exact spline-pair archive.')
            if (version <= EXACT_SPLINE_SPLINE_SEAM_ARCHIVE
                    and any(has_sketch_surface_projection_manifest(manifest, mode) for mode in SPLINE_SPLINE_SEAM_MODES)
                    != (version == EXACT_SPLINE_SPLINE_SEAM_ARCHIVE)):
                raise ValueError('Unsupported native seam exact spline-pair archive.')
            if (version <= EXACT_SPLINE_SPLINE_V_ARCHIVE
                    and has_sketch_surface_projection_manifest(manifest, EXACT_SPLINE_SPLINE_V_SECTION)
                    != (version == EXACT_SPLINE_SPLINE_V_ARCHIVE)):
                raise ValueError('Unsupported transverse V exact spline-pair archive.')
            if (version <= PIECEWISE_TORUS_ARC_ARCHIVE
                    and has_sketch_surface_projection_manifest(manifest, PIECEWISE_TORUS_ARC_CLOSEST)
                    != (version == PIECEWISE_TORUS_ARC_ARCHIVE)):
                raise ValueError('Unsupported finite toroidal arc Closest Point archive.')
            if (version <= PIECEWISE_TORUS_ARCHIVE
                    and has_sketch_surface_projection_manifest(manifest, PIECEWISE_TORUS_CLOSEST)
                    != (version == PIECEWISE_TORUS_ARCHIVE)):
                raise ValueError('Unsupported finite toroidal Closest Point archive.')
            if (version <= PIECEWISE_SPHERE_ARCHIVE
                    and has_sketch_surface_projection_manifest(manifest,PIECEWISE_SPHERE_CLOSEST)
                    != (version == PIECEWISE_SPHERE_ARCHIVE)):
                raise ValueError('Unsupported finite spherical Closest Point archive.')
            if (version <= MATERIAL_IDENTITY_ARCHIVE
                    and material_identity_archive_used(manifest) != (version == MATERIAL_IDENTITY_ARCHIVE)):
                raise ValueError('Unsupported reviewed material body identity archive.')
            if (version <= PIECEWISE_CONE_ARCHIVE
                    and has_sketch_surface_projection_manifest(manifest,PIECEWISE_CONE_CLOSEST)
                    != (version == PIECEWISE_CONE_ARCHIVE)):
                raise ValueError('Unsupported finite conical Closest Point archive.')
            if (version <= PIECEWISE_CYLINDER_ARCHIVE
                    and has_sketch_surface_projection_manifest(manifest,PIECEWISE_CYLINDER_CLOSEST)
                    != (version == PIECEWISE_CYLINDER_ARCHIVE)):
                raise ValueError('Unsupported finite cylindrical Closest Point archive.')
            if (version <= ROUND_GUIDE_PATH_ARCHIVE
                    and round_guide_path_archive_used(manifest) != (version == ROUND_GUIDE_PATH_ARCHIVE)):
                raise ValueError('Unsupported Round Guide Path Sweep archive.')
            if (version <= ROTARY_SECTOR_ARCHIVE
                    and _uses_rotary_solid_sweep(manifest) != (version == ROTARY_SECTOR_ARCHIVE)):
                raise ValueError('Unsupported Rotary Solid Sweep archive.')
            if (version <= NATIVE_OPEN_LOFT_BORE_ARCHIVE
                    and _uses_native_open_loft_bores(manifest) != (version == NATIVE_OPEN_LOFT_BORE_ARCHIVE)):
                raise ValueError('Unsupported native Open Loft bore archive.')
            if (version <= NATIVE_LOFT_BORE_ARCHIVE
                    and _uses_native_loft_bores(manifest) != (version == NATIVE_LOFT_BORE_ARCHIVE)):
                raise ValueError('Unsupported native Loft bore archive.')
            if (version <= ELLIPTICAL_POLYGON_COMBINED_ARCHIVE
                    and _uses_elliptical_polygon_combined(manifest) != (version == ELLIPTICAL_POLYGON_COMBINED_ARCHIVE)):
                raise ValueError('Unsupported combined Elliptical Closed Polygon archive.')
            if (version <= ELLIPTICAL_POLYGON_BORE_ARCHIVE
                    and _uses_elliptical_polygon_bores(manifest) != (version == ELLIPTICAL_POLYGON_BORE_ARCHIVE)):
                raise ValueError('Unsupported Elliptical Closed Polygon bore archive.')
            if (version <= ELLIPTICAL_POLYGON_CORRESPONDENCE_ARCHIVE
                    and _uses_elliptical_polygon_correspondence(manifest)
                    != (version == ELLIPTICAL_POLYGON_CORRESPONDENCE_ARCHIVE)):
                raise ValueError('Unsupported Elliptical Closed Polygon correspondence archive.')
            if (version <= ELLIPTICAL_POLYGON_RING_ARCHIVE
                    and _uses_elliptical_polygon_ring(manifest) != (version == ELLIPTICAL_POLYGON_RING_ARCHIVE)):
                raise ValueError('Unsupported Elliptical Closed Polygon Loft archive.')
            if (version <= CLOSED_POLYGON_RESAMPLE_ARCHIVE
                    and _uses_closed_polygon_resample(manifest) != (version == CLOSED_POLYGON_RESAMPLE_ARCHIVE)):
                raise ValueError('Unsupported Resampled Closed Polygon Loft archive.')
            if (version <= CLOSED_POLYGON_MULTI_BORE_ARCHIVE
                    and _uses_closed_polygon_multi_bore(manifest) != (version == CLOSED_POLYGON_MULTI_BORE_ARCHIVE)):
                raise ValueError('Unsupported Closed Polygon Multi-Bore Loft archive.')
            if (version <= CLOSED_POLYGON_CORNERS_ARCHIVE
                    and _uses_closed_polygon_corners(manifest) != (version == CLOSED_POLYGON_CORNERS_ARCHIVE)):
                raise ValueError('Unsupported Closed Polygon Corner Loft archive.')
            if (version <= CLOSED_POLYGON_BORE_ARCHIVE
                    and _uses_closed_polygon_bore(manifest) != (version == CLOSED_POLYGON_BORE_ARCHIVE)):
                raise ValueError('Unsupported Closed Polygon Loft Bore archive.')
            if (version <= CLOSED_POLYGON_RING_ARCHIVE
                    and _uses_closed_polygon_ring(manifest) != (version == CLOSED_POLYGON_RING_ARCHIVE)):
                raise ValueError('Unsupported Closed Polygon Loft archive.')
            if (version <= SYNCHRONIZED_CURVED_RAIL_ARCHIVE
                    and _uses_synchronized_rail(manifest) != (version == SYNCHRONIZED_CURVED_RAIL_ARCHIVE)):
                raise ValueError('Unsupported Exact Synchronized Rail archive.')
            if (version <= EXACT_PARALLEL_TWIST_ARCHIVE
                    and _uses_exact_parallel_twist(manifest) != (version == EXACT_PARALLEL_TWIST_ARCHIVE)):
                raise ValueError('Unsupported Exact Parallel Twist archive.')
            if (version <= RATIONAL_RADIUS_ARCHIVE
                    and _uses_rational_radius(manifest) != (version == RATIONAL_RADIUS_ARCHIVE)):
                raise ValueError('Invalid rational spline varying-radius law archive version.')
            required_round_archive = _round_profile_archive(manifest)
            uses_paired_revolve = any(paired_revolve_limits_used(args)
                                      for args in _feature_records(manifest, 'revolve'))
            if version < required_round_archive:
                raise ValueError('Invalid native round-rim Fillet archive version.')
            if ((uses_paired_revolve and version < REVOLVE_PAIRED_LIMIT_ARCHIVE)
                    or (version == REVOLVE_PAIRED_LIMIT_ARCHIVE and not uses_paired_revolve)):
                raise ValueError('Invalid two finite Revolve stops archive version.')
            if version in MODE_ARCHIVES and version != required_round_archive:
                raise ValueError('Invalid native round-rim Fillet archive version.')
            if (version <= SPLINE_SURFACE_EXTRUDE_ARCHIVE
                    and _uses_spline_surface_extrude(manifest) != (version == SPLINE_SURFACE_EXTRUDE_ARCHIVE)):
                raise ValueError('Unsupported spline Surface Extrude archive.')
            if (version <= EXACT_SPLINE_SPLINE_SECTION_ARCHIVE
                    and (_advanced_projection_archive_version(manifest) == EXACT_SPLINE_SPLINE_SECTION_ARCHIVE)
                    != (version == EXACT_SPLINE_SPLINE_SECTION_ARCHIVE)):
                raise ValueError('Unsupported Exact Spline Intersection archive.')
            if (version <= EXACT_EXTRUDED_FACE_SECTION_ARCHIVE
                    and (_advanced_projection_archive_version(manifest) == EXACT_EXTRUDED_FACE_SECTION_ARCHIVE)
                    != (version == EXACT_EXTRUDED_FACE_SECTION_ARCHIVE)):
                raise ValueError('Unsupported Exact Extruded Face Intersection archive.')
            if (version <= EXACT_AFFINE_SKETCH_SECTION_ARCHIVE
                    and (_advanced_projection_archive_version(manifest) == EXACT_AFFINE_SKETCH_SECTION_ARCHIVE)
                    != (version == EXACT_AFFINE_SKETCH_SECTION_ARCHIVE)):
                raise ValueError('Unsupported Exact Sketch Intersection archive.')
            if (version <= POLYGON_WALL_ARCHIVE
                    and _uses_polygon_wall_support(manifest) != (version == POLYGON_WALL_ARCHIVE)):
                raise ValueError('This file uses an unsupported Polygon Loft wall archive.')
            if (version <= POLYGON_DIRECTION_ARCHIVE
                    and _uses_polygon_direction(manifest) != (version == POLYGON_DIRECTION_ARCHIVE)):
                raise ValueError('This file uses an unsupported Polygon Direction archive.')
            if (version <= CLOSED_CIRCULAR_RAIL_ARCHIVE
                    and _uses_closed_circular_rail(manifest) != (version == CLOSED_CIRCULAR_RAIL_ARCHIVE)):
                raise ValueError('This file uses an unsupported Closed Circular Rail archive.')
            if (version <= PLANAR_NORMAL_RAIL_ARCHIVE
                    and _uses_planar_normal_rail(manifest) != (version == PLANAR_NORMAL_RAIL_ARCHIVE)):
                raise ValueError('This file uses an unsupported exact Normal Rail archive.')
            if (version <= SPATIAL_RAIL_ROTATION_ARCHIVE
                    and _uses_spatial_rail_rotation(manifest) != (version == SPATIAL_RAIL_ROTATION_ARCHIVE)):
                raise ValueError('This file uses an unsupported spatial rail rotation archive.')
            if (version <= CIRCULAR_CHAIN_ARCHIVE
                    and _uses_circular_guide_chain(manifest) != (version == CIRCULAR_CHAIN_ARCHIVE)):
                raise ValueError('This file uses an unsupported circular Sweep chain archive.')
            if (version <= PERIODIC_FIT_CURVATURES_ARCHIVE and
                    has_periodic_fit_curvatures_manifest(manifest) != (version == PERIODIC_FIT_CURVATURES_ARCHIVE)):
                raise ValueError('Invalid periodic fit curvature archive version.')
            if (version <= PERIODIC_FIT_TANGENTS_ARCHIVE and
                    has_periodic_fit_tangents_manifest(manifest) != (version == PERIODIC_FIT_TANGENTS_ARCHIVE)):
                raise ValueError('Invalid periodic fit tangent archive version.')
            if (version <= MIXED_FIT_HANDLES_ARCHIVE and
                    has_mixed_fit_handles(_snapshot_graph_records(manifest)) != (version == MIXED_FIT_HANDLES_ARCHIVE)):
                raise ValueError('Invalid mixed endpoint/interior fit spline handle data version in snapshot.')
            if (version <= MESH_ATTACHMENT_ARCHIVE_VERSION
                    and has_mesh_attachments(manifest.get('meshes')) != (version == MESH_ATTACHMENT_ARCHIVE_VERSION)):
                raise ValueError('Invalid native mesh component attachment archive version.')
            if (version <= SHELL_REGION_SET_ARCHIVE_VERSION
                    and has_shell_region_bookmarks(manifest.get('view')) != (version == SHELL_REGION_SET_ARCHIVE_VERSION)):
                raise ValueError('Invalid shell region selection set archive version.')
            if (version <= EXTRUSION_SHELL_REGION_ARCHIVE and
                    has_extrusion_shell_region_bookmarks(manifest.get('view')) != (version == EXTRUSION_SHELL_REGION_ARCHIVE)):
                raise ValueError('Invalid extrusion shell selection archive version.')
            if (version <= LOFT_SHELL_REGION_ARCHIVE and
                    has_loft_shell_region_bookmarks(manifest.get('view')) != (version == LOFT_SHELL_REGION_ARCHIVE)):
                raise ValueError('Invalid ruled loft shell selection archive version.')
            if (version <= ORIENTED_VIEWCUBE_ARCHIVE_VERSION
                    and _uses_oriented_viewcube(manifest) != (version == ORIENTED_VIEWCUBE_ARCHIVE_VERSION)):
                raise ValueError('Invalid oriented ViewCube archive version.')
            component_sketches = _uses_component_sketches(manifest)
            if (version <= COMPONENT_SKETCH_ARCHIVE_VERSION
                    and component_sketches != (version == COMPONENT_SKETCH_ARCHIVE_VERSION)):
                raise ValueError('Invalid component sketch ownership archive version.')
            component_origins = _uses_component_origin_visibility(manifest)
            if (version <= COMPONENT_ORIGIN_ARCHIVE_VERSION
                    and component_origins != (version == COMPONENT_ORIGIN_ARCHIVE_VERSION)):
                raise ValueError('Invalid component origin visibility archive version.')
            component_opacity = _uses_component_opacities(manifest)
            if (version <= COMPONENT_OPACITY_ARCHIVE_VERSION
                    and component_opacity != (version == COMPONENT_OPACITY_ARCHIVE_VERSION)):
                raise ValueError('Invalid component opacity archive version.')
            typed_design = _uses_typed_design_capabilities(manifest)
            if version <= DESIGN_INTENT_ARCHIVE_VERSION and typed_design != (version == DESIGN_INTENT_ARCHIVE_VERSION):
                raise ValueError('Invalid design type archive version.')
            if version < CONE_VECTOR_LINK_VERSION and any(has_sketch_surface_projection_manifest(manifest,mode)
                                                           for mode in VECTOR_CONE_MODES):
                raise ValueError('Unsupported exact cone surface projection archive data.')
            if (version <= HEAL_ADVANCED_PARTITIONS_VERSION
                    and _uses_advanced_seam_heal(manifest) != (version == HEAL_ADVANCED_PARTITIONS_VERSION)):
                raise ValueError('Invalid advanced seam healing archive version.')
            if (version <= NESTED_COMPONENT_DATUM_ARCHIVE
                    and nested_component_datum_archive_used(manifest) != (version == NESTED_COMPONENT_DATUM_ARCHIVE)):
                raise ValueError('Invalid nested component construction archive version.')
            if (version <= COMPONENT_DATUM_ARCHIVE
                    and component_datum_archive_used(manifest)!=(version==COMPONENT_DATUM_ARCHIVE)):
                raise ValueError('Invalid component construction archive version.')
            if (version <= COMPONENT_COIL_ARCHIVE
                    and component_coil_archive_used(manifest)!=(version==COMPONENT_COIL_ARCHIVE)):
                raise ValueError('Invalid component Coil archive version.')
            if (version <= COMPONENT_COMBINE_MULTI_ARCHIVE
                    and component_combine_multi_archive_used(manifest) != (version == COMPONENT_COMBINE_MULTI_ARCHIVE)):
                raise ValueError('Invalid component Combine batch archive version.')
            if (version <= COMPONENT_SPLIT_FACE_ARCHIVE
                    and component_split_face_archive_used(manifest) != (version == COMPONENT_SPLIT_FACE_ARCHIVE)):
                raise ValueError('Invalid component Split Face archive version.')
            if (version <= COMPONENT_SPLIT_PLANES_ARCHIVE
                    and component_split_planes_archive_used(manifest) != (version == COMPONENT_SPLIT_PLANES_ARCHIVE)):
                raise ValueError('Invalid component multi-plane Split Body archive version.')
            if (version <= COMPONENT_SPLIT_ARCHIVE
                    and component_split_archive_used(manifest) != (version == COMPONENT_SPLIT_ARCHIVE)):
                raise ValueError('Invalid component Split Body archive version.')
            if (version <= COMPONENT_COMBINE_ARCHIVE
                    and component_combine_archive_used(manifest) != (version == COMPONENT_COMBINE_ARCHIVE)):
                raise ValueError('Invalid component Combine archive version.')
            if (version <= COMPONENT_PIPE_ARCHIVE
                    and component_pipe_archive_used(manifest)!=(version==COMPONENT_PIPE_ARCHIVE)):
                raise ValueError('Invalid component Pipe archive version.')
            if (version <= COMPONENT_SWEEP_ARCHIVE
                    and component_sweep_archive_used(manifest)!=(version==COMPONENT_SWEEP_ARCHIVE)):
                raise ValueError('Invalid component Sweep archive version.')
            if (version <= COMPONENT_LOFT_ARCHIVE
                    and component_loft_archive_used(manifest)!=(version==COMPONENT_LOFT_ARCHIVE)):
                raise ValueError('Invalid component Loft archive version.')
            if (version <= HEAL_PARTITIONED_MOUTHS_ARCHIVE
                    and _uses_partitioned_blind_mouths(manifest)!=(version==HEAL_PARTITIONED_MOUTHS_ARCHIVE)):
                raise ValueError('Invalid partitioned blind pocket healing archive version.')
            if (version <= CURVES_SPLINE_OPENINGS_ARCHIVE
                    and _uses_spline_iso_split(manifest, CURVES_SPLINE_OPENINGS_SPLIT) != (version == CURVES_SPLINE_OPENINGS_ARCHIVE)):
                raise ValueError('Invalid opening-aware spline curve Split Face archive.')
            if (version <= CONIC_SPLINE_OPENINGS_ARCHIVE
                    and _uses_conic_openings_split(manifest) != (version == CONIC_SPLINE_OPENINGS_ARCHIVE)):
                raise ValueError('Invalid opening-aware conic Split Face archive.')
            if (version <= CONIC_SPLINE_SPLIT_ARCHIVE
                    and _uses_spline_iso_split(manifest, CONIC_SPLINE_SPLIT) != (version == CONIC_SPLINE_SPLIT_ARCHIVE)):
                raise ValueError('Invalid conic spline Split Face archive.')
            if (version <= WEIGHTED_SPLINE_SPLIT_ARCHIVE
                    and _uses_spline_iso_split(manifest, WEIGHTED_SPLINE_SPLIT) != (version == WEIGHTED_SPLINE_SPLIT_ARCHIVE)):
                raise ValueError('Invalid weighted spline Split Face archive.')
            if (version <= RATIONAL_SPLINE_SPLIT_ARCHIVE
                    and _uses_spline_iso_split(manifest, RATIONAL_SPLINE_SPLIT) != (version == RATIONAL_SPLINE_SPLIT_ARCHIVE)):
                raise ValueError('Invalid rational spline Split Face archive.')
            if (version <= SPLINE_ISO_SPLIT_ARCHIVE
                    and _uses_spline_iso_split(manifest)!=(version==SPLINE_ISO_SPLIT_ARCHIVE)):
                raise ValueError('Invalid spline iso Split Face archive version.')
            if (version <= GENERATED_VECTOR_SPLIT_ARCHIVE
                    and _uses_generated_vector_split(manifest)!=(version==GENERATED_VECTOR_SPLIT_ARCHIVE)):
                raise ValueError('Invalid generated vector Split Face archive version.')
            if (version <= HOLED_SPLINE_SPLIT_ARCHIVE
                    and generated_split_archive_used(manifest, holed=True) != (version == HOLED_SPLINE_SPLIT_ARCHIVE)):
                raise ValueError('Invalid retained openings Split Body archive.')
            if (version <= ODD_POLYGON_DIAMETER_ARCHIVE
                    and _uses_odd_polygon_diameter(manifest) != (version == ODD_POLYGON_DIAMETER_ARCHIVE)):
                raise ValueError('Invalid odd polygon diameter archive version.')
            if (version <= RADIAL_REFERENCE_DISPLAY_ARCHIVE
                    and _uses_radial_reference_display(manifest) != (version == RADIAL_REFERENCE_DISPLAY_ARCHIVE)):
                raise ValueError('Invalid named radial reference display archive version.')
            if (version <= COMPLETE_SURFACE_SPLIT_VERSION
                    and _uses_closest_round_curves_split(manifest, COMPLETE_SURFACE_SPLIT)
                    != (version == COMPLETE_SURFACE_SPLIT_VERSION)):
                raise ValueError('Invalid complete surface Split Face archive version.')
            if (version <= PLANAR_NATIVE_CONIC_SPLIT_VERSION
                    and _uses_closest_round_curves_split(manifest, PLANAR_NATIVE_CONIC_SPLIT)
                    != (version == PLANAR_NATIVE_CONIC_SPLIT_VERSION)):
                raise ValueError('Invalid native planar conic Split Face archive version.')
            if (version <= TRIMMED_CONIC_SPHERE_SPLIT_VERSION
                    and _uses_closest_round_curves_split(manifest, TRIMMED_CONIC_SPHERE_SPLIT)
                    != (version == TRIMMED_CONIC_SPHERE_SPLIT_VERSION)):
                raise ValueError('Invalid trimmed conic sphere Split Face archive version.')
            if (version <= CENTRAL_CONIC_SPHERE_SPLIT_VERSION
                    and _uses_closest_round_curves_split(manifest, CENTRAL_CONIC_SPHERE_SPLIT)
                    != (version == CENTRAL_CONIC_SPHERE_SPLIT_VERSION)):
                raise ValueError('Invalid central conic sphere Split Face archive version.')
            if (version <= MOVE_MIXED_ENDS_ARCHIVE
                    and _uses_move_mixed_ends(manifest) != (version == MOVE_MIXED_ENDS_ARCHIVE)):
                raise ValueError('Invalid mixed end move archive version.')
            if (version <= MOVE_ROUND_ENDS_ARCHIVE
                    and _uses_move_round_ends(manifest) != (version == MOVE_ROUND_ENDS_ARCHIVE)):
                raise ValueError('Invalid round end move archive version.')
            if (version <= MOVE_PRISMATIC_ENDS_ARCHIVE
                    and _uses_move_prismatic_ends(manifest) != (version == MOVE_PRISMATIC_ENDS_ARCHIVE)):
                raise ValueError('Invalid prismatic end move archive version.')
            if (version <= MOVE_AXIAL_CAPS_ARCHIVE
                    and _uses_move_axial_caps(manifest) != (version == MOVE_AXIAL_CAPS_ARCHIVE)):
                raise ValueError('Invalid native axial cap move archive version.')
            if (version <= GENERATED_SPLIT_ARCHIVE
                    and generated_split_archive_used(manifest)!=(version==GENERATED_SPLIT_ARCHIVE)):
                raise ValueError('Invalid generated Split Body archive version.')
            if (version <= COMPONENT_REVOLVE_ARCHIVE
                    and component_revolve_archive_used(manifest)!=(version==COMPONENT_REVOLVE_ARCHIVE)):
                raise ValueError('Invalid component Revolve archive version.')
            if (version <= COMPONENT_EXTRUDE_ARCHIVE
                    and component_extrude_archive_used(manifest)!=(version==COMPONENT_EXTRUDE_ARCHIVE)):
                raise ValueError('Invalid component Extrude archive version.')
            if (version <= OWNED_EXTRUDE_PROFILES_ARCHIVE
                    and owned_extrude_profiles_archive_used(manifest) != (version == OWNED_EXTRUDE_PROFILES_ARCHIVE)):
                raise ValueError('Invalid independent component Extrude profiles archive version.')
            if (version <= DIRECT_DOCUMENT_ARCHIVE
                    and validate_direct_document_archive(manifest)!=(version==DIRECT_DOCUMENT_ARCHIVE)):
                raise ValueError('Invalid direct modeling document archive version.')
            if (version <= ISO_GUIDE_PATH_ARCHIVE
                    and iso_guide_path_archive_used(manifest)!=(version==ISO_GUIDE_PATH_ARCHIVE)):
                raise ValueError('Invalid native isocurve Sweep path archive version.')
            if (version <= INDEPENDENT_GUIDE_ARCHIVE
                    and independent_guide_archive_used(manifest)!=(version==INDEPENDENT_GUIDE_ARCHIVE)):
                raise ValueError('Invalid independent Sweep guide archive version.')
            if (version <= INTERIOR_GUIDE_ARCHIVE
                    and interior_guide_archive_used(manifest)!=(version==INTERIOR_GUIDE_ARCHIVE)):
                raise ValueError('Invalid exact interior guide archive version.')
            if (version <= CURVED_RAIL_SCALE_ARCHIVE
                    and _uses_curved_rail_scale(manifest)!=(version==CURVED_RAIL_SCALE_ARCHIVE)):
                raise ValueError('Invalid exact curved rail archive version.')
            if (version <= MODELED_TAPER_SINK_ARCHIVE
                    and _uses_modeled_taper_sink(manifest)!=(version==MODELED_TAPER_SINK_ARCHIVE)):
                raise ValueError('Invalid modeled NPT countersink archive version.')
            if (version <= PRESERVED_EXTERNAL_ARCHIVE
                    and preserved_external_archive_used(manifest)!=(version==PRESERVED_EXTERNAL_ARCHIVE)):
                raise ValueError('Invalid preserved external member archive version.')
            if (version <= ROUND_PRISMATIC_CAP_ARCHIVE
                    and _uses_round_prism_cap(manifest)!=(version==ROUND_PRISMATIC_CAP_ARCHIVE)):
                raise ValueError('Invalid round prismatic cap archive version.')
            if (version <= SPLINE_CAP_REPLACEMENT_ARCHIVE
                    and _uses_spline_cap_replacement(manifest)!=(version==SPLINE_CAP_REPLACEMENT_ARCHIVE)):
                raise ValueError('Invalid spline cap replacement archive version.')
            if (version <= SPHERICAL_BAND_TRANSITION_ARCHIVE
                    and _uses_spherical_band_transition(manifest)!=(version==SPHERICAL_BAND_TRANSITION_ARCHIVE)):
                raise ValueError('Invalid spherical band transition archive version.')
            if (version <= STEPPED_ROUND_REPLACEMENT_ARCHIVE
                    and _uses_stepped_round_replacement(manifest)!=(version==STEPPED_ROUND_REPLACEMENT_ARCHIVE)):
                raise ValueError('Invalid stepped round replacement archive version.')
            if (version <= TAPERED_PASSAGE_STOCK_MOVE_ARCHIVE and _uses_tapered_passage_stock_move(manifest)
                    != (version == TAPERED_PASSAGE_STOCK_MOVE_ARCHIVE)):
                raise ValueError('Invalid tapered passage stock Move Faces archive.')
            if (version <= TAPERED_PASSAGE_WALL_REPLACEMENT_ARCHIVE and _uses_tapered_passage_wall_replacement(manifest)
                    != (version == TAPERED_PASSAGE_WALL_REPLACEMENT_ARCHIVE)):
                raise ValueError('Invalid tapered passage Replace Face wall archive.')
            if (version <= TAPERED_PASSAGE_WALL_OFFSET_ARCHIVE
                    and _uses_tapered_passage_wall_offset(manifest) != (version == TAPERED_PASSAGE_WALL_OFFSET_ARCHIVE)):
                raise ValueError('Invalid tapered passage wall offset archive.')
            if (version <= TAPERED_PASSAGE_REPLACEMENT_ARCHIVE
                    and _uses_tapered_passage_replacement(manifest) != (version == TAPERED_PASSAGE_REPLACEMENT_ARCHIVE)):
                raise ValueError('Invalid tapered passage Replace Face archive.')
            if (version <= TAPERED_PASSAGE_OFFSET_ARCHIVE
                    and _uses_tapered_passage_offset(manifest) != (version == TAPERED_PASSAGE_OFFSET_ARCHIVE)):
                raise ValueError('Invalid tapered passage cap offset archive.')
            if (version <= STEPPED_ROUND_ARCHIVE
                    and _uses_stepped_round_offsets(manifest)!=(version==STEPPED_ROUND_ARCHIVE)):
                raise ValueError('Invalid stepped round offset archive version.')
            if (version <= MODELED_TAPER_TAP_ARCHIVE
                    and _uses_modeled_taper_tap(manifest)!=(version==MODELED_TAPER_TAP_ARCHIVE)):
                raise ValueError('Invalid modeled NPT archive version.')
            if (version <= MIXED_FACE_MIRROR_ARCHIVE
                    and _uses_mixed_face_mirror(manifest) != (version == MIXED_FACE_MIRROR_ARCHIVE)):
                raise ValueError('Invalid mixed Face Mirror archive version.')
            if (version <= FACE_MIXED_SEEDS_ARCHIVE
                    and _uses_mixed_face_pattern(manifest) != (version == FACE_MIXED_SEEDS_ARCHIVE)):
                raise ValueError('Invalid mixed Face Pattern archive version.')
            if (version <= CLOSEST_ROUND_CURVES_SPLIT_VERSION
                    and _uses_closest_round_curves_split(manifest) != (version == CLOSEST_ROUND_CURVES_SPLIT_VERSION)):
                raise ValueError('Invalid extended closest round curve Split Face archive version.')
            if (version <= EQUATORIAL_SPLINE_SPLIT_VERSION
                    and _uses_closest_round_curves_split(manifest, EQUATORIAL_SPLINE_SPLIT)
                    != (version == EQUATORIAL_SPLINE_SPLIT_VERSION)):
                raise ValueError('Invalid equatorial spline Split Face archive.')
            if (version <= MERIDIAN_SPLINE_SPLIT_VERSION
                    and _uses_closest_round_curves_split(manifest, MERIDIAN_SPLINE_SPLIT)
                    != (version == MERIDIAN_SPLINE_SPLIT_VERSION)):
                raise ValueError('Invalid native meridian spline Split Face archive version.')
            if (version <= CONE_VECTOR_SPLIT_VERSION
                    and _uses_cone_vector_split(manifest) != (version == CONE_VECTOR_SPLIT_VERSION)):
                raise ValueError('Invalid exact cone line Split Face archive version.')
            if (version <= ADVANCED_SOLID_OFFSETS_VERSION
                    and _uses_advanced_solid_offsets(manifest) != (version == ADVANCED_SOLID_OFFSETS_VERSION)):
                raise ValueError('Invalid advanced solid Offset Face archive version.')
            if (version <= SPLIT_FACE_TOOL_OPTIONS_VERSION
                    and _uses_split_face_tool_options(manifest) != (version == SPLIT_FACE_TOOL_OPTIONS_VERSION)):
                raise ValueError('Invalid adjusted Split Face tool archive version.')
            if (version <= HEAL_CURVED_MOUTHS_VERSION
                    and _uses_curved_blind_mouths(manifest) != (version == HEAL_CURVED_MOUTHS_VERSION)):
                raise ValueError('Invalid curved blind pocket healing archive version.')
            if (version <= BOUNDARY_FILL_GROUPS_VERSION
                    and _uses_boundary_action_groups(manifest) != (version == BOUNDARY_FILL_GROUPS_VERSION)):
                raise ValueError('Invalid grouped Boundary Fill archive version.')
            if (version <= ROUND_PAIR_ANGLES_VERSION
                    and _uses_round_draft_pair(manifest) != (version == ROUND_PAIR_ANGLES_VERSION)):
                raise ValueError('Invalid independent concentric Draft archive version.')
            if (version <= ROUND_SHELL_WALLS_VERSION
                    and _uses_independent_round_shell(manifest) != (version == ROUND_SHELL_WALLS_VERSION)):
                raise ValueError('Invalid independent Round Shell archive version.')
            if (version <= DRAFT_FACE_ANGLES_VERSION
                    and _uses_draft_face_angles(manifest) != (version == DRAFT_FACE_ANGLES_VERSION)):
                raise ValueError('Invalid independent Draft angles archive version.')
            if (version <= TAPERED_FULL_ROUND_VERSION
                    and _uses_tapered_full_round(manifest) != (version == TAPERED_FULL_ROUND_VERSION)):
                raise ValueError('Invalid tapered Full Round archive version.')
            if (version <= PRISMATIC_SIDE_WALLS_VERSION
                    and _uses_prismatic_side_wall_mode(manifest) != (version == PRISMATIC_SIDE_WALLS_VERSION)):
                raise ValueError('Invalid prismatic side wall edit archive version.')
            if (version <= HINGED_SINGLE_ARCHIVE
                    and _uses_single_hinged_tool(manifest) != (version == HINGED_SINGLE_ARCHIVE)):
                raise ValueError('Invalid hinged single splitting tool archive.')
            if (version <= HINGED_SPLIT_ARCHIVE
                    and _uses_native_batch_extension(manifest, HINGED_SHEET_ROW) != (version == HINGED_SPLIT_ARCHIVE)):
                raise ValueError('Invalid native hinged sheet partition archive.')
            if (version <= NATIVE_BATCH_GENERATED_EXTENT_VERSION
                    and _uses_native_batch_extension(manifest, NATIVE_GENERATED_EXTENT_ROW)
                    != (version == NATIVE_BATCH_GENERATED_EXTENT_VERSION)):
                raise ValueError('Invalid native generated extent partition archive.')
            if (version <= NATIVE_BATCH_SPLINE_RANGE_VERSION
                    and _uses_native_batch_extension(manifest, NATIVE_SPLINE_RANGE_ROW) != (version == NATIVE_BATCH_SPLINE_RANGE_VERSION)):
                raise ValueError('Invalid native spline range partition archive.')
            if (version <= NATIVE_SPLIT_REVIEW_VERSION
                    and _uses_native_split_review(manifest) != (version == NATIVE_SPLIT_REVIEW_VERSION)):
                raise ValueError('Invalid finite native Split Body archive version.')
            if (version <= MOVE_CURVED_BLIND_GROUPS_ARCHIVE
                    and _uses_move_curved_blind_groups(manifest)!=(version==MOVE_CURVED_BLIND_GROUPS_ARCHIVE)):
                raise ValueError('Invalid grouped curved blind cavity move archive version.')
            if (version <= MOVE_CURVED_BLIND_ARCHIVE
                    and _uses_move_curved_blind_pockets(manifest)!=(version==MOVE_CURVED_BLIND_ARCHIVE)):
                raise ValueError('Invalid curved blind cavity move archive version.')
            if (version <= MOVE_BLIND_POCKET_GROUPS_ARCHIVE
                    and _uses_move_blind_pocket_groups(manifest)!=(version==MOVE_BLIND_POCKET_GROUPS_ARCHIVE)):
                raise ValueError('Invalid grouped move blind pockets archive version.')
            if (version <= MOVE_BLIND_POCKETS_ARCHIVE
                    and _uses_move_blind_pockets(manifest)!=(version==MOVE_BLIND_POCKETS_ARCHIVE)):
                raise ValueError('Invalid move blind pockets archive version.')
            if (version <= MOVE_OPENING_GROUPS_VERSION
                    and _uses_move_opening_groups(manifest) != (version == MOVE_OPENING_GROUPS_VERSION)):
                raise ValueError('Invalid grouped Move Openings archive version.')
            if (version <= DUAL_CAP_REPLACEMENT_VERSION
                    and _uses_dual_prismatic_caps(manifest) != (version == DUAL_CAP_REPLACEMENT_VERSION)):
                raise ValueError('Invalid dual prismatic cap replacement archive version.')
            if (version <= MOVE_FACE_GROUPS_VERSION
                    and _uses_move_face_groups(manifest) != (version == MOVE_FACE_GROUPS_VERSION)):
                raise ValueError('Invalid grouped Move Faces archive version.')
            if (version <= SHELL_FACE_WALLS_VERSION
                    and _uses_shell_face_walls(manifest) != (version == SHELL_FACE_WALLS_VERSION)):
                raise ValueError('Invalid independent Shell walls archive version.')
            if (version <= BOUNDARY_TOOL_OPTIONS_VERSION
                    and _uses_boundary_tool_options(manifest) != (version == BOUNDARY_TOOL_OPTIONS_VERSION)):
                raise ValueError('Invalid Boundary Fill tool options archive version.')
            if (version <= COMBINE_BODY_GROUPS_VERSION
                    and _uses_combine_body_groups(manifest) != (version == COMBINE_BODY_GROUPS_VERSION)):
                raise ValueError('Invalid grouped Combine archive version.')
            if (version <= BOUNDARY_ANALYTIC_VERSION
                    and _uses_boundary_analytic_review(manifest) != (version == BOUNDARY_ANALYTIC_VERSION)):
                raise ValueError('Invalid Boundary Fill analytic-side archive version.')
            if (version <= COMBINE_BODY_BATCH_VERSION
                    and _uses_combine_body_batch(manifest) != (version == COMBINE_BODY_BATCH_VERSION)):
                raise ValueError('Invalid shared-tool Combine archive version.')
            if (version <= TILTED_CAP_REPLACEMENT_VERSION
                    and _uses_tilted_cap_replacement(manifest) != (version == TILTED_CAP_REPLACEMENT_VERSION)):
                raise ValueError('Invalid tilted cap replacement archive version.')
            if (version <= NATIVE_THROUGH_CURVED_MOVE_ARCHIVE
                    and _uses_native_curved_move(manifest) != (version == NATIVE_THROUGH_CURVED_MOVE_ARCHIVE)):
                raise ValueError('Invalid curved native passage move archive.')
            if (version <= NATIVE_THROUGH_ROTATION_ARCHIVE
                    and _uses_native_through_rotation(manifest) != (version == NATIVE_THROUGH_ROTATION_ARCHIVE)):
                raise ValueError('Invalid native passage rotation archive.')
            if (version <= MOVE_NATIVE_THROUGH_GROUPS_ARCHIVE
                    and _uses_native_through_groups(manifest) != (version == MOVE_NATIVE_THROUGH_GROUPS_ARCHIVE)):
                raise ValueError('Invalid native passage group translation archive.')
            if (version <= MOVE_NATIVE_THROUGH_ARCHIVE
                    and _uses_native_through_move(manifest) != (version == MOVE_NATIVE_THROUGH_ARCHIVE)):
                raise ValueError('Invalid native through-passage Move Faces archive.')
            if (version <= HEAL_CURVED_THROUGH_ARCHIVE
                    and _uses_curved_through_heal(manifest) != (version == HEAL_CURVED_THROUGH_ARCHIVE)):
                raise ValueError('Invalid curved through-passage Heal archive.')
            if (version <= HEAL_NATIVE_THROUGH_ARCHIVE
                    and _uses_native_through_heal(manifest) != (version == HEAL_NATIVE_THROUGH_ARCHIVE)):
                raise ValueError('Invalid native through-passage Heal archive.')
            if (version <= HEAL_BLIND_POCKETS_VERSION
                    and _uses_blind_pocket_heal(manifest) != (version == HEAL_BLIND_POCKETS_VERSION)):
                raise ValueError('Invalid blind-pocket healing archive version.')
            if (version <= CLIP_AXIAL_SPLIT_VERSION
                    and _uses_clipped_axial_split(manifest) != (version == CLIP_AXIAL_SPLIT_VERSION)):
                raise ValueError('Invalid clipped axial Split Face archive version.')
            if (version <= SPLIT_FACE_GROUPS_VERSION
                    and _uses_split_face_groups(manifest) != (version == SPLIT_FACE_GROUPS_VERSION)):
                raise ValueError('Invalid grouped Split Face archive version.')
            if (version <= MIXED_BATCH_VERSION
                    and _uses_mixed_batch_split(manifest) != (version == MIXED_BATCH_VERSION)):
                raise ValueError('Invalid multi-body Split Body archive version.')
            if (version <= CLIP_PLANAR_SPLIT_VERSION
                    and _uses_clipped_planar_split(manifest) != (version == CLIP_PLANAR_SPLIT_VERSION)):
                raise ValueError('Invalid clipped planar Split Face archive version.')
            if (version <= NATIVE_EDGE_SPLIT_VERSION
                    and _uses_native_edge_split(manifest) != (version == NATIVE_EDGE_SPLIT_VERSION)):
                raise ValueError('Invalid native edge Split Face archive version.')
            if (version <= EXTENDED_ROUND_SPLIT_VERSION
                    and _uses_extended_round_split(manifest) != (version == EXTENDED_ROUND_SPLIT_VERSION)):
                raise ValueError('Invalid extended round Split Face archive version.')
            if (version <= _POSITIONED_BENDS_ARCHIVE_VERSION
                    and _uses_positioned_bends(manifest) != (version == _POSITIONED_BENDS_ARCHIVE_VERSION)):
                raise ValueError('Invalid positioned parallel bends archive version.')
            if (version <= _INDEPENDENT_CORNER_ARCHIVE_VERSION
                    and _uses_independent_corner(manifest) != (version == _INDEPENDENT_CORNER_ARCHIVE_VERSION)):
                raise ValueError('Invalid independent corner bends archive version.')
            if (version <= _OPPOSITE_RETURNS_ARCHIVE_VERSION
                    and _uses_opposite_returns(manifest) != (version == _OPPOSITE_RETURNS_ARCHIVE_VERSION)):
                raise ValueError('Invalid opposite edge returns archive version.')
            if (version <= _PANE_GRID_ARCHIVE_VERSION
                    and _uses_pane_grids(manifest) != (version == _PANE_GRID_ARCHIVE_VERSION)):
                raise ValueError('Invalid per-view layout grid archive version.')
            if (version <= _NAMED_DISPLAY_ARCHIVE_VERSION
                    and _uses_named_display(manifest) != (version == _NAMED_DISPLAY_ARCHIVE_VERSION)):
                raise ValueError('Invalid named view display archive version.')
            if (version <= _GRID_PLANE_ARCHIVE_VERSION
                    and _uses_grid_plane(manifest) != (version == _GRID_PLANE_ARCHIVE_VERSION)):
                raise ValueError('Invalid layout grid plane archive version.')
            if (version <= _MULTI_SHELL_ARCHIVE_VERSION
                    and _uses_multi_shell(manifest) != (version == _MULTI_SHELL_ARCHIVE_VERSION)):
                raise ValueError('Invalid multiple-body shell archive version.')
            if (version <= _ROUND_DRAFT_ARCHIVE_VERSION
                    and _uses_round_draft(manifest) != (version == _ROUND_DRAFT_ARCHIVE_VERSION)):
                raise ValueError('Invalid round draft or pull axis archive version.')
            if (version <= _CYLINDER_CONTACT_ARCHIVE_VERSION
                    and _uses_cylinder_contact(manifest) != (version == _CYLINDER_CONTACT_ARCHIVE_VERSION)):
                raise ValueError('Invalid cylindrical contact archive version.')
            if (version <= _JOINT_CONTACT_POLICY_ARCHIVE_VERSION
                    and _uses_joint_contact_policy(manifest) != (version == _JOINT_CONTACT_POLICY_ARCHIVE_VERSION)):
                raise ValueError('Invalid contact policy after assembly joint archive version.')
            if (version <= _ASSEMBLY_POSE_PRESET_ARCHIVE_VERSION
                    and _uses_assembly_pose_presets(manifest) != (version == _ASSEMBLY_POSE_PRESET_ARCHIVE_VERSION)):
                raise ValueError('Invalid assembly position preset archive version.')
            if (version <= _SERIAL_JOINT_ARCHIVE_VERSION
                    and _uses_serial_joints(manifest) != (version == _SERIAL_JOINT_ARCHIVE_VERSION)):
                raise ValueError('Invalid following assembly joint archive version.')
            if (version <= _PARALLEL_SHEET_ARCHIVE_VERSION
                    and _uses_parallel_sheet(manifest) != (version == _PARALLEL_SHEET_ARCHIVE_VERSION)):
                raise ValueError('Invalid parallel sheet bend archive version.')
            if (version <= _PARALLEL_JOINT_ARCHIVE_VERSION
                    and _uses_parallel_joints(manifest) != (version == _PARALLEL_JOINT_ARCHIVE_VERSION)):
                raise ValueError('Invalid same-type scalar joint archive version.')
            if (version <= _REVIEWED_PATTERN_COMPUTE_ARCHIVE_VERSION
                    and _uses_reviewed_pattern_compute(manifest) != (version == _REVIEWED_PATTERN_COMPUTE_ARCHIVE_VERSION)):
                raise ValueError('Invalid reviewed feature pattern compute archive version.')
            if (version <= _SPATIAL_PATTERN_ARCHIVE_VERSION
                    and _uses_spatial_component_pattern(manifest) != (version == _SPATIAL_PATTERN_ARCHIVE_VERSION)):
                raise ValueError('Invalid spatial component pattern archive version.')
            ellipse_identity = _uses_concentric_profile_identity(manifest, ellipse=True)
            if version <= ELLIPSE_PROFILE_ARCHIVE and ellipse_identity != (version == ELLIPSE_PROFILE_ARCHIVE):
                raise ValueError('Invalid concentric ellipse profile identity archive version.')
            ellipse_bore = any(ELLIPTICAL_DIRECTION_BORE in args for args in _feature_records(manifest, 'loft'))
            if version <= ELLIPTICAL_BORE_ARCHIVE and ellipse_bore != (version == ELLIPTICAL_BORE_ARCHIVE):
                raise ValueError('Invalid elliptical Direction bore archive version.')
            ellipse_end = any(ELLIPTICAL_DIRECTION in args for args in _feature_records(manifest, 'loft'))
            if version <= ELLIPTICAL_DIRECTION_ARCHIVE and ellipse_end != (version == ELLIPTICAL_DIRECTION_ARCHIVE):
                raise ValueError('Invalid Ellipse End Conditions archive version.')
            polygon_point = any(POLYGON_POINT_TIPS in args for args in _feature_records(manifest, 'loft'))
            if version <= POLYGON_POINT_ARCHIVE and polygon_point != (version == POLYGON_POINT_ARCHIVE):
                raise ValueError('Invalid polygon Point Tangent archive version.')
            rotated_axial = any(ROTATED_AXIAL_SECTIONS in args for args in _feature_records(manifest, 'loft'))
            if version <= ROTATED_AXIAL_ARCHIVE and rotated_axial != (version == ROTATED_AXIAL_ARCHIVE):
                raise ValueError('Invalid rotated Point Tangent archive version.')
            offset_axial = any(OFFSET_AXIAL_CENTERS in args for args in _feature_records(manifest, 'loft'))
            if version <= OFFSET_AXIAL_ARCHIVE and offset_axial != (version == OFFSET_AXIAL_ARCHIVE):
                raise ValueError('Invalid offset Point Tangent archive version.')
            variable_axial = any(VARIABLE_AXIAL_TIPS in args for args in _feature_records(manifest, 'loft'))
            if version <= VARIABLE_AXIAL_ARCHIVE and variable_axial != (version == VARIABLE_AXIAL_ARCHIVE):
                raise ValueError('Invalid variable Point Tangent archive version.')
            if (version <= _EXTENDED_LOFT_ARCHIVE_VERSION
                    and _uses_extended_loft(manifest) != (version == _EXTENDED_LOFT_ARCHIVE_VERSION)):
                raise ValueError('Invalid extended Loft archive version.')
            if (version <= _TRI_CORNER_ARCHIVE_VERSION
                    and _uses_trihedral_corner(manifest) != (version == _TRI_CORNER_ARCHIVE_VERSION)):
                raise ValueError('Invalid Setback or Blend corner archive version.')
            if (version <= _LINKED_COIL_ARCHIVE_VERSION
                    and _uses_linked_coil(manifest) != (version == _LINKED_COIL_ARCHIVE_VERSION)):
                raise ValueError('Invalid linked Coil archive version.')
            if (version <= _FLAT_SPIRAL_ARCHIVE_VERSION
                    and _uses_flat_spiral(manifest) != (version == _FLAT_SPIRAL_ARCHIVE_VERSION)):
                raise ValueError('Invalid flat spiral archive version.')
            uses_thread_class = _uses_thread_class_profile(manifest)
            if version <= THREAD_CLASS_ARCHIVE and uses_thread_class != (version == THREAD_CLASS_ARCHIVE):
                raise ValueError('Invalid thread class profile archive version.')
            if (version <= NUMBERED_CLASS_ARCHIVE
                    and _uses_numbered_unified_class(manifest) != (version == NUMBERED_CLASS_ARCHIVE)):
                raise ValueError('Invalid numbered Unified class archive version.')
            if (version <= MODELED_UNIFIED_CLASS_ARCHIVE
                    and _uses_modeled_unified_class(manifest) != (version == MODELED_UNIFIED_CLASS_ARCHIVE)):
                raise ValueError('Invalid historical modeled class archive version.')
            if (version <= UNIFIED_BORE_THREAD_ARCHIVE
                    and _uses_unified_bore_thread_class(manifest) != (version == UNIFIED_BORE_THREAD_ARCHIVE)):
                raise ValueError('Invalid Unified internal Thread archive version.')
            if (version <= UNIFIED_EXTERNAL_CLASS_ARCHIVE
                    and _uses_unified_external_class(manifest) != (version == UNIFIED_EXTERNAL_CLASS_ARCHIVE)):
                raise ValueError('Invalid Unified external class archive version.')
            if (version <= UNIFIED_INTERNAL_CLASS_ARCHIVE
                    and _uses_unified_internal_class(manifest) != (version == UNIFIED_INTERNAL_CLASS_ARCHIVE)):
                raise ValueError('Invalid Unified internal class archive version.')
            if (version <= _ADVANCED_TAP_ARCHIVE_VERSION
                    and _uses_advanced_tap(manifest) != (version == _ADVANCED_TAP_ARCHIVE_VERSION)):
                raise ValueError('Invalid advanced tap archive version.')
            if (version <= _TANGENT_RELATIONSHIP_ARCHIVE_VERSION and
                    _uses_tangent_relationship(manifest) != (version == _TANGENT_RELATIONSHIP_ARCHIVE_VERSION)):
                raise ValueError('Invalid Slider Tangency archive version.')
            if (version <= _ROUND_SURFACE_ARCHIVE_VERSION
                    and _uses_round_surface(manifest) != (version == _ROUND_SURFACE_ARCHIVE_VERSION)):
                raise ValueError('Invalid round surface archive version.')
            if (version <= _COORDINATED_FACE_ARCHIVE_VERSION
                    and _uses_coordinated_face_edits(manifest) != (version == _COORDINATED_FACE_ARCHIVE_VERSION)):
                raise ValueError('Invalid coordinated face edit archive version.')
            if (version <= _REFERENCED_SCALE_ARCHIVE_VERSION
                    and _uses_referenced_scale(manifest) != (version == _REFERENCED_SCALE_ARCHIVE_VERSION)):
                raise ValueError('Invalid referenced Scale archive version.')
            if (version <= _REFERENCED_MOVE_ARCHIVE_VERSION
                    and _uses_referenced_move(manifest) != (version == _REFERENCED_MOVE_ARCHIVE_VERSION)):
                raise ValueError('Invalid referenced Move archive version.')
            if (version <= _PROJECTED_FACE_SPLIT_ARCHIVE_VERSION
                    and _uses_projected_face_split(manifest) != (version == _PROJECTED_FACE_SPLIT_ARCHIVE_VERSION)):
                raise ValueError('Invalid native projected Split Face archive version.')
            if (version <= _MIXED_SPLIT_ARCHIVE_VERSION
                    and _uses_mixed_body_split(manifest) != (version == _MIXED_SPLIT_ARCHIVE_VERSION)):
                raise ValueError('Invalid native mixed Split Body archive version.')
            if (version <= _MULTI_PLANE_SPLIT_ARCHIVE_VERSION
                    and _uses_multi_plane_split(manifest) != (version == _MULTI_PLANE_SPLIT_ARCHIVE_VERSION)):
                raise ValueError('Invalid native multi-plane split format version.')
            if (version <= _OFFSET_FACE_SETS_ARCHIVE_VERSION
                    and _uses_face_offset_sets(manifest) != (version == _OFFSET_FACE_SETS_ARCHIVE_VERSION)):
                raise ValueError('Invalid native independent face offset version.')
            if (version <= _EXACT_FACE_OFFSET_ARCHIVE_VERSION
                    and _uses_exact_face_offset(manifest) != (version == _EXACT_FACE_OFFSET_ARCHIVE_VERSION)):
                raise ValueError('Invalid native exact face offset format version.')
            if (version <= _ROUND_FACE_EDIT_ARCHIVE_VERSION
                    and _uses_round_face_edits(manifest) != (version == _ROUND_FACE_EDIT_ARCHIVE_VERSION)):
                raise ValueError('Invalid native round face edit format version.')
            if (version <= _SURFACE_FRACTION_ARCHIVE_VERSION
                    and _uses_surface_path_fraction(manifest) != (version == _SURFACE_FRACTION_ARCHIVE_VERSION)):
                raise ValueError('Invalid native Surface Sweep distance data version.')
            rail_prefix = any(RAIL_PREFIX in args for args in _feature_records(manifest, 'sweep'))
            if (version <= _RAIL_PREFIX_ARCHIVE_VERSION
                    and rail_prefix != (version == _RAIL_PREFIX_ARCHIVE_VERSION)):
                raise ValueError('Invalid synchronized guide rail Sweep data version.')
            meridian = any('meridian_section' in args for args in _feature_records(manifest, 'sweep_arc_surface'))
            if (version <= _MERIDIAN_SWEEP_ARCHIVE_VERSION
                    and meridian != (version == _MERIDIAN_SWEEP_ARCHIVE_VERSION)):
                raise ValueError('Invalid native meridian Surface Sweep data version.')
            ruled_loft = any(_feature_records(manifest, 'ruled_surface_loft'))
            if (version <= _RULED_SURFACE_LOFT_ARCHIVE_VERSION
                    and ruled_loft != (version == _RULED_SURFACE_LOFT_ARCHIVE_VERSION)):
                raise ValueError('Invalid native ruled surface loft data version.')
            model_chain = any(SOLID_PATH_CHAIN in args for args in _feature_records(manifest, 'sweep'))
            if (version <= _MODEL_SWEEP_CHAIN_ARCHIVE_VERSION
                    and model_chain != (version == _MODEL_SWEEP_CHAIN_ARCHIVE_VERSION)):
                raise ValueError('Invalid native model edge chain Sweep data version.')
            full_revolve = _uses_full_revolution(manifest)
            if (version <= _FULL_REVOLUTION_ARCHIVE_VERSION
                    and full_revolve != (version == _FULL_REVOLUTION_ARCHIVE_VERSION)):
                raise ValueError('Invalid Full Revolve data version.')
            derived_parameters = _uses_derive_parameters(manifest)
            if version <= DERIVE_PARAMETER_ARCHIVE and derived_parameters != (version == DERIVE_PARAMETER_ARCHIVE):
                raise ValueError('Invalid derived parameter data version.')
            translation = any(TRANSLATION_MODE in args for args in _feature_records(manifest, 'linear_solid_sweep'))
            if version <= TRANSLATION_ARCHIVE and translation != (version == TRANSLATION_ARCHIVE):
                raise ValueError('Invalid reviewed Solid Sweep translation data version.')
            sweep_version = _legacy_solid_sweep_version(manifest)
            if ((version in _LEGACY_SOLID_SWEEP_ARCHIVES and sweep_version != version)
                    or (version == _SOLID_SWEEP_ARCHIVE_VERSION and not sweep_version)
                    or (version < _SOLID_SWEEP_ARCHIVE_VERSION
                        and version not in _LEGACY_SOLID_SWEEP_ARCHIVES and sweep_version)):
                raise ValueError('Invalid native Solid Sweep data version.')
            if (version <= _FACE_IMAGE_ARCHIVE_VERSION
                    and has_face_image_pattern(manifest) != (version == _FACE_IMAGE_ARCHIVE_VERSION)):
                raise ValueError('Invalid planar face image data version.')
            if (version <= CYLINDER_PATTERN_ARCHIVE_VERSION
                    and has_cylinder_pattern_manifest(manifest) != (version == CYLINDER_PATTERN_ARCHIVE_VERSION)):
                raise ValueError('Invalid cylindrical face texture data version.')
            if (version <= SECTION_SUPPORT_ARCHIVE_VERSION
                    and has_section_support_manifest(manifest) != (version == SECTION_SUPPORT_ARCHIVE_VERSION)):
                raise ValueError('Invalid linked section support data version.')
            if (version <= MIXED_RULE_ARCHIVE
                    and _uses_mixed_rule(manifest) != (version == MIXED_RULE_ARCHIVE)):
                raise ValueError('Invalid mixed Rule Fillet archive version.')
            if (version <= CIRCULAR_CHORD_ARCHIVE
                    and _uses_circular_chord(manifest) != (version == CIRCULAR_CHORD_ARCHIVE)):
                raise ValueError('Invalid circular chord Fillet archive version.')
            if (version <= ARC_RADIUS_ARCHIVE
                    and _uses_arc_radius(manifest) != (version == ARC_RADIUS_ARCHIVE)):
                raise ValueError('Invalid circular-arc radius law archive version.')
            if ((version < NATIVE_RADIUS_ARCHIVE and _uses_native_radius(manifest))
                    or (version == NATIVE_RADIUS_ARCHIVE and not _uses_native_radius(manifest))):
                raise ValueError('Invalid native varying-radius law archive version.')
            if ((version < NATIVE_CHORD_ARCHIVE and _uses_native_chord(manifest))
                    or (version == NATIVE_CHORD_ARCHIVE and not _uses_native_chord(manifest))):
                raise ValueError('Invalid native chord Fillet archive version.')
            if (version <= CIRCULAR_CHAMFER_ARCHIVE
                    and _uses_circular_chamfer(manifest) != (version == CIRCULAR_CHAMFER_ARCHIVE)):
                raise ValueError('Invalid circular Chamfer archive version.')
            if (version <= EXTENDED_ROUND_ARCHIVE
                    and _uses_extended_round(manifest) != (version == EXTENDED_ROUND_ARCHIVE)):
                raise ValueError('Invalid extended Full Round archive version.')
            if (version <= THREAD_STATION_ARCHIVE
                    and _uses_thread_stations(manifest) != (version == THREAD_STATION_ARCHIVE)):
                raise ValueError('Invalid Thread construction plane archive version.')
            if (version <= THREAD_SET_ARCHIVE
                    and _uses_thread_face_sets(manifest) != (version == THREAD_SET_ARCHIVE)):
                raise ValueError('Invalid cylindrical Thread face set archive version.')
            if (version <= PLANAR_HOLE_LIMIT_ARCHIVE
                    and _uses_planar_hole_options(manifest) != (version == PLANAR_HOLE_LIMIT_ARCHIVE)):
                raise ValueError('Invalid planar Hole limit archive version.')
            if (version <= HOLE_RIMS_ARCHIVE
                    and _uses_hole_rims(manifest) != (version == HOLE_RIMS_ARCHIVE)):
                raise ValueError('Invalid circular Hole opening archive version.')
            if (version <= ROUND_HOLE_LIMIT_ARCHIVE
                    and _uses_round_hole_limit(manifest) != (version == ROUND_HOLE_LIMIT_ARCHIVE)):
                raise ValueError('Invalid round Hole depth limit archive version.')
            if (version <= HOLE_REFERENCE_ARCHIVE
                    and _uses_circular_hole_reference(manifest) != (version == HOLE_REFERENCE_ARCHIVE)):
                raise ValueError('Invalid circular Hole position reference archive version.')
            polygon_taper = any(POLYGON_PARALLEL_TAPER in args for args in _feature_records(manifest, 'sweep'))
            if version <= POLYGON_PARALLEL_TAPER_ARCHIVE and polygon_taper != (version == POLYGON_PARALLEL_TAPER_ARCHIVE):
                raise ValueError('Invalid Exact Polygon Taper archive version.')
            exact_taper = any(EXACT_PARALLEL_TAPER in args for args in _feature_records(manifest, 'sweep'))
            if version <= EXACT_PARALLEL_TAPER_ARCHIVE and exact_taper != (version == EXACT_PARALLEL_TAPER_ARCHIVE):
                raise ValueError('Invalid Exact Parallel Taper archive version.')
            exact_parallel = any(EXACT_PARALLEL_SWEEP in args for args in _feature_records(manifest, 'sweep'))
            if version <= EXACT_PARALLEL_ARCHIVE and exact_parallel != (version == EXACT_PARALLEL_ARCHIVE):
                raise ValueError('Invalid Exact Parallel Sweep archive version.')
            if (version <= MODEL_GUIDE_ARCHIVE
                    and _uses_native_sweep_guide(manifest) != (version == MODEL_GUIDE_ARCHIVE)):
                raise ValueError('Invalid native Sweep guide archive version.')
            if (version <= PLACED_PRIMITIVE_ARCHIVE
                    and _uses_placed_primitive(manifest) != (version == PLACED_PRIMITIVE_ARCHIVE)):
                raise ValueError('Invalid placed primitive archive version.')
            if (version <= TORUS_SURFACE_ARCHIVE_VERSION
                    and _uses_toroidal_surface(manifest) != (version == TORUS_SURFACE_ARCHIVE_VERSION)):
                raise ValueError('Invalid toroidal surface feature data version.')
            if (version <= ROUND_PATTERN_ARCHIVE_VERSION
                    and has_new_round_pattern_manifest(manifest) != (version == ROUND_PATTERN_ARCHIVE_VERSION)):
                raise ValueError('Invalid round face texture data version.')
            colored_material = has_material_base_color(_snapshot_graph_records(manifest))
            if (version <= _MATERIAL_COLOR_ARCHIVE_VERSION
                    and colored_material != (version == _MATERIAL_COLOR_ARCHIVE_VERSION)):
                raise ValueError('Invalid physical material base color data version.')
            mean_curvature = has_mean_curvature_manifest(manifest)
            if (version <= _MEAN_CURVATURE_ARCHIVE_VERSION
                    and mean_curvature != (version == _MEAN_CURVATURE_ARCHIVE_VERSION)):
                raise ValueError('Invalid mean curvature data version.')
            ground_display = _uses_ground_display(manifest)
            if version <= _GROUND_ARCHIVE_VERSION and ground_display != (version == _GROUND_ARCHIVE_VERSION):
                raise ValueError('Invalid viewport ground plane, shadow or Joint Origins data version.')
            nested_assembly = _uses_nested_assembly(manifest)
            if version in _LEGACY_NESTED_ASSEMBLY_ARCHIVES:
                locks = has_component_manifest(manifest, ('component_ground_to_parent', 'component_pose_pin'))
                if not nested_assembly or locks != (version == 149):
                    raise ValueError('Invalid legacy nested assembly archive data.')
            elif ((version == _NESTED_ASSEMBLY_ARCHIVE_VERSION and not nested_assembly)
                  or (version < _NESTED_ASSEMBLY_ARCHIVE_VERSION and nested_assembly)):
                raise ValueError('Unsupported nested assembly archive data.')
            extended_assembly = _uses_extended_assembly(manifest)
            if ((version == _ASSEMBLY_ARCHIVE_VERSION and not extended_assembly)
                    or (version < _ASSEMBLY_ARCHIVE_VERSION and extended_assembly)):
                raise ValueError('Unsupported extended assembly archive data.')
            drawing_version = _drawing_archive_version(manifest)
            if version in _LEGACY_DRAWING_ARCHIVE_VERSIONS:
                if drawing_version != 144 or _legacy_drawing_archive_version(manifest) != version:
                    raise ValueError('Invalid legacy orthographic drawing data version in snapshot.')
            elif (version < drawing_version
                    or (version in _DRAWING_ARCHIVE_VERSIONS and version != drawing_version)):
                raise ValueError('Unsupported native drawing archive data.')
            sheet_version = _sheet_archive_version(manifest)
            if version in _LEGACY_RELIEF_ARCHIVE_VERSIONS:
                if not 146 <= sheet_version <= 147 or _legacy_relief_archive_version(manifest) != version:
                    raise ValueError('Invalid legacy bend-end relief data version in snapshot.')
            elif (version < sheet_version
                    or (version in _SHEET_ARCHIVE_VERSIONS and version != sheet_version)):
                raise ValueError('Unsupported sheet metal archive data.')
            surface_version = _surface_archive_version(manifest)
            if (version < surface_version
                    or (version in _SURFACE_ARCHIVE_VERSIONS and version != surface_version)):
                raise ValueError('Unsupported native surface archive data.')
            projection_version = _advanced_projection_archive_version(manifest)
            if (version < projection_version or
                    ((version in _PROJECTION_ARCHIVE_VERSIONS or version in (ROUND_FACE_RELINK_ARCHIVE, ROUND_FACE_SUPPORT_ARCHIVE, ROUND_FACE_MULTI_ARCHIVE, EMBEDDED_PIPE_ARCHIVE, FIXED_SECTION_PIPE_ARCHIVE, STOCKED_FIXED_SECTION_PIPE_ARCHIVE, NATIVE_BEZIER_PIPE_ARCHIVE, NATIVE_C1_PIPE_ARCHIVE, NATIVE_PERIODIC_TRIM_PIPE_ARCHIVE, NATIVE_CLOSED_SPLINE_PIPE_ARCHIVE, NATIVE_PARABOLA_PIPE_ARCHIVE, NATIVE_HYPERBOLA_PIPE_ARCHIVE, CYLINDER_SPLINE_RIM_PIPE_ARCHIVE, EXACT_ORTHOGRAPHIC_CONIC_ARCHIVE, EXACT_ORTHOGRAPHIC_SPLINE_ARCHIVE, EXACT_ORTHOGRAPHIC_PERIODIC_ARCHIVE, EXACT_ORTHOGRAPHIC_PERIODIC_SPAN_ARCHIVE, BREP_BLEND_ENDS_ARCHIVE, ORTHOGRAPHIC_CONIC_SHADOW_ARCHIVE))
                     and version != projection_version)):
                raise ValueError('Unsupported surface projection archive data.')
            if (version < construction_version or
                    (version in _CONSTRUCTION_ARCHIVE_VERSIONS and version != construction_version)):
                raise ValueError('Unsupported construction archive data.')
            form_version = _form_archive_version(manifest)
            if ((version in _FORM_ARCHIVE_VERSIONS and version != form_version)
                    or form_version > version):
                raise ValueError('Unsupported Form archive data.')
            view = manifest.get('view')
            if version <= 79 and (version == 79) != _has_face_pattern_manifest(manifest):
                raise ValueError('Invalid face pattern data version in snapshot.')
            if version < 79 and (version == 78) != has_appearance_finish_manifest(manifest):
                raise ValueError('Invalid appearance finish data version in snapshot.')
            if version < 78 and (version == 77) != has_appearance_asset_manifest(manifest):
                raise ValueError('Invalid appearance swatch data version in snapshot.')
            if version >= 77:
                validate_document_view(view)
            has_face_appearances = isinstance(view, dict) and 'face_appearances' in view
            if ((version < 77 and (version == 76) != has_face_appearances)
                    or (has_face_appearances and not validate_face_appearances(view['face_appearances']))):
                raise ValueError('Invalid face appearance data version in snapshot.')
            if version < 76 and (version == 75) != has_environment_analysis_manifest(manifest):
                raise ValueError('Invalid Environment Map Analysis data version in snapshot.')
            if version < 75 and (version == 74) != has_component_manifest(manifest, (RIGID_POSITION_SET_KIND,)):
                raise ValueError('Invalid rigid component position data version in snapshot.')
            if version < 74 and (version == 73) != has_component_manifest(manifest, (POSITION_SET_KIND,)):
                raise ValueError('Invalid component position set version in snapshot.')
            if version < 73 and (version == 72) != _uses_scalar_motion_links(manifest):
                raise ValueError('Invalid Motion Link or dual scalar joint version in snapshot.')
            if version < 72 and (version == 71) != _uses_joint_symbols(manifest):
                raise ValueError('Invalid joint visibility version in snapshot.')
            if _uses_joint_symbols(manifest) and not validate_visibility(manifest['visibility']).get('visible_joint_symbols'):
                raise ValueError('The joint visibility list must not be empty.')
            if version < 71 and (version == 70) != _uses_extended_joint_limits(manifest):
                raise ValueError('Invalid independent joint motion limits version in snapshot.')
            if version < 70 and (version == 69) != _uses_assembly_context(manifest):
                raise ValueError('Invalid assembly context version in snapshot.')
            if version < 69 and (version == 68) != has_component_manifest(manifest, (DERIVE_SKETCH_KIND,)):
                raise ValueError('Invalid derived sketch version in snapshot.')
            if version < 68 and (version == 67) != has_component_manifest(manifest, DERIVED_KINDS):
                raise ValueError('Invalid derived solid version in snapshot.')
            if version < 67 and (version == 66) != has_component_manifest(manifest, (DETACHED_KIND,)):
                raise ValueError('Invalid detached local component version in snapshot.')
            if version < 66 and (version == 65) != has_component_manifest(manifest, (EXTERNAL_KIND,)):
                raise ValueError('Invalid external component version in snapshot.')
            if version < 65 and (version == 64) != has_component_manifest(manifest, (LINKED_KIND, REMOVE_MEMBER_KIND)):
                raise ValueError('Invalid linked component version or individual Remove version in snapshot.')
            if version < 64 and (version == 63) != has_component_manifest(manifest, (REMOVE_KIND,)):
                raise ValueError('Invalid Timeline Remove version in snapshot.')
            if version < 63 and (version == 62) != _uses_v62_component_properties(manifest):
                raise ValueError('Invalid component properties version in snapshot.')
            if version < 62 and (version == 61) != has_component_manifest(manifest, ('base_feature',)):
                raise ValueError('Invalid Base Feature version in snapshot.')
            if version < 61 and (version == 60) != _uses_v60_model_dimension_links(manifest):
                raise ValueError('Invalid model dimension link version in snapshot.')
            if version < 60 and (version == 59) != _uses_v59_text_user_parameters(manifest):
                raise ValueError('Invalid text user parameter version in snapshot.')
            if version < 59 and (version == 58) != _uses_v58_quantity_expressions(manifest):
                raise ValueError('Invalid quantity expression version in snapshot.')
            if version < 58 and (version == 57) != _uses_v57_native_emboss(manifest):
                raise ValueError('Invalid native Emboss data version in snapshot.')
            if version < 57 and (version == 56) != _uses_v56_mirror(manifest):
                raise ValueError('Invalid native Mirror data version in snapshot.')
            if version < 56 and (version == 55) != _uses_v55_construction_pattern(manifest):
                raise ValueError('Invalid Construction Pattern data version in snapshot.')
            if version < 55 and (version == 54) != _uses_v54_feature_pattern(manifest):
                raise ValueError('Invalid ordered Feature Pattern data version in snapshot.')
            if version < 54 and (version == 53) != _uses_v53_body_pattern(manifest):
                raise ValueError('Invalid independent body pattern slot data version in snapshot.')
            if version < 53 and (version == 52) != has_component_manifest(manifest, ('face_pattern',)):
                raise ValueError('Invalid native Face Pattern data version in snapshot.')
            if version < 52 and (version == 51) != _uses_v51_align(manifest):
                raise ValueError('Invalid spatial Align data version in snapshot.')
            if version < 51 and (version == 50) != has_component_manifest(manifest, ('replace_face', 'delete_face_heal', 'move_planar_faces')):
                raise ValueError('Invalid face replacement or healing data version (including Move Faces) in snapshot.')
            if version < 50 and (version == 49) != _uses_v49_modify(manifest):
                raise ValueError('Invalid Boundary Fill data version, Rib/Web reinforcement or surface Split Body version in snapshot.')
            if version < 49 and (version == 48) != _uses_v48_edge_treatments(manifest):
                raise ValueError('Invalid solid edge treatment data version in snapshot.')
            if version < 48 and (version == 47) != _uses_v47_hole_options(manifest):
                raise ValueError('Invalid parametric Hole data version in snapshot.')
            if version < 47 and (version == 46) != has_v46_loft_options(manifest):
                raise ValueError('Invalid parametric Loft data version in snapshot.')
            if version < 46 and (version == 45) != (has_component_manifest(manifest, (PIPE_KIND,)) or has_v45_sweep_options(manifest)):
                raise ValueError('Invalid parametric Pipe or Sweep data version in snapshot.')
            if version < 45 and (version == 44) != (has_v44_thin_chain_manifest(manifest) or has_v44_extrude_options(manifest)):
                raise ValueError('Invalid reviewed Thin Extrude tangent-chain data version or new Extrude profile/extent/scope version in snapshot.')
            if version < 44 and (version == 43) != has_v43_construction_manifest(manifest):
                raise ValueError('Invalid associative construction data version in snapshot.')
            if version < 43 and (version == 42) != (has_advanced_sketch_text_manifest(manifest)
                                                     or has_canvas_placement_manifest(manifest)):
                raise ValueError('Invalid advanced sketch text or canvas face data version in snapshot.')
            if version < 42 and (version == 41) != has_v41_sketch_pattern_manifest(manifest):
                raise ValueError('Invalid circular sketch pattern spacing or suppression, or second rectangular direction/default sketch axes data version in snapshot.')
            if version < 41 and (version == 40) != (has_v40_sketch_offset_manifest(manifest)
                                                     or has_v40_sketch_corner_manifest(manifest)):
                raise ValueError('Invalid exact elliptical offset data version, new profile or spline offset data, or advanced sketch chamfer and fillet data version in snapshot.')
            if version < 40 and (version == 39) != (has_sketch_curve_blend_manifest(manifest) or has_v39_sketch_constraint(manifest)):
                raise ValueError('Invalid G1/G2 sketch Blend or sliding spline attachment/continuity data version in snapshot.')
            if version < 39 and (version == 38) != (has_periodic_fit_spline_manifest(manifest)
                                   or has_interior_fit_tangent_manifest(manifest) or has_fit_curvature_manifest(manifest)):
                raise ValueError('Invalid periodic fit spline, interior tangent or curvature data version in snapshot.')
            if version < 38 and (version == 37) != _uses_arc_tangent_dimension(manifest):
                raise ValueError('Invalid arc tangent dimension data version in snapshot.')
            if version in (1, 2) and (version == 2) != ('meshes' in manifest):
                raise ValueError('Invalid mesh data version in snapshot.')
            has_canvas = 'canvas_image' in manifest
            if ((version == 3 and not has_canvas) or (version in (1, 2) and has_canvas)
                    or (has_canvas and not isinstance(manifest['canvas_image'], dict))):
                raise ValueError('Invalid canvas data version in snapshot.')
            if version < 5 and (version == 4) != has_component_manifest(manifest):
                raise ValueError('Invalid component data version in snapshot.')
            if version < 6 and (version == 5) != has_surface_manifest(manifest):
                raise ValueError('Invalid surface body data version in snapshot.')
            if version < 7 and (version == 6) != has_component_manifest(manifest, (PLACEMENT_KIND,)):
                raise ValueError('Invalid component placement data version in snapshot.')
            if version < 8 and (version == 7) != has_component_manifest(manifest, (JOINT_ORIGIN,)):
                raise ValueError('Invalid joint origin data version in snapshot.')
            if version < 9 and (version == 8) != has_component_manifest(manifest, (JOINT_BETWEEN_FACES,)):
                raise ValueError('Invalid Between Faces Joint Origin data version in snapshot.')
            if version < 10 and (version == 9) != has_component_manifest(manifest, (JOINT_EDGE_INTERSECTION,)):
                raise ValueError('Invalid Edge Intersection Joint Origin data version in snapshot.')
            caps = _joint_frame_capabilities(manifest)
            has_joint_adjustments, has_joint_direction, has_body_lock, has_multiple_rigid, has_target_adjustment = caps
            if version < 11 and (version == 10) != has_joint_adjustments:
                raise ValueError('Invalid local Joint Origin adjustments data version in snapshot.')
            if version < 12 and (version == 11) != has_component_manifest(manifest, JOINT_CENTER_KINDS):
                raise ValueError('Invalid Circular or Planar Face Center Joint Origin data version in snapshot.')
            if version < 13 and (version == 12) != has_joint_direction:
                raise ValueError('Invalid Joint Origin X Direction data version in snapshot.')
            if version < 14 and (version == 13) != (has_body_lock or has_component_manifest(manifest, (RIGID_JOINT_KIND,))):
                raise ValueError('Invalid aligned Rigid Joint data version in snapshot.')
            if version < 15 and (version == 14) != has_multiple_rigid:
                raise ValueError('Invalid multiple independent rigid joints data version in snapshot.')
            has_blend = has_sketch_line_blend_manifest(manifest)
            if version < 16 and (version == 15) != (has_target_adjustment or has_blend):
                raise ValueError('Invalid rigid-joint target adjustment data version or sketch Blend data version in snapshot.')
            if version < 17 and (version == 16) != _uses_v16_data(manifest):
                raise ValueError('Invalid Revolute Joint data version, Sketch Pattern distribution or Point Patch data version in snapshot.')
            if version < 18 and (version == 17) != _uses_v17_data(manifest):
                raise ValueError('Invalid Sketch Pattern suppression or Closed Stitch data version in snapshot.')
            if version < 19 and (version == 18) != _uses_v18_data(manifest):
                raise ValueError('Invalid tolerant Stitch data version in snapshot.')
            if version < 20 and (version == 19) != has_component_manifest(manifest, (SLIDER_JOINT_KIND, SWEEP_ARC_SURFACE_KIND)):
                raise ValueError('Invalid Slider Joint data version or arc Sweep data version in snapshot.')
            if version < 21 and (version == 20) != _uses_v20_data(manifest):
                raise ValueError('Invalid As-Built Rigid Joint data version, vertex Projection, cylindrical Offset or Y-up view data version in snapshot.')
            if version < 22 and (version == 21) != _uses_v21_data(manifest):
                raise ValueError('Invalid Cylindrical Joint data version, surface Projection or Split Trim data version in snapshot.')
            if version < 23 and (version == 22) != has_component_manifest(manifest, (PIN_SLOT_JOINT_KIND, RESTORE_OUTER_TRIM_KIND)):
                raise ValueError('Invalid Pin-Slot Joint data version or Restore Outer Trim data version in snapshot.')
            if version < 24 and (version == 23) != has_component_manifest(manifest, (PLANAR_JOINT_KIND, EXTEND_OPPOSITE_SURFACE_KIND)):
                raise ValueError('Invalid Planar Joint data version or Opposite Extend data version in snapshot.')
            if version < 25 and (version == 24) != has_component_manifest(manifest, (BALL_JOINT_KIND, TWO_POINT_PATCH_KIND)):
                raise ValueError('Invalid Ball Joint data version or Two-Point Patch data version in snapshot.')
            if version < 26 and (version == 25) != has_component_manifest(manifest, (RIGID_GROUP_KIND, CYLINDRICAL_THICKEN_KIND)):
                raise ValueError('Invalid Rigid Group data version or cylindrical Thicken data version in snapshot.')
            if version < 27 and (version == 26) != _uses_v26_data(manifest):
                raise ValueError('Invalid Text Frame or symmetric cylindrical Thicken data version in snapshot.')
            if version < 28 and (version == 27) != _uses_v27_data(manifest):
                raise ValueError('Invalid Text Frame alignment or cylindrical Thicken Cut data version in snapshot.')
            if version < 29 and (version == 28) != _uses_v28_data(manifest):
                raise ValueError('Invalid ViewCube Front or cylindrical Extend data version in snapshot.')
            if version < 30 and (version == 29) != has_custom_zebra_manifest(manifest):
                raise ValueError('Invalid custom Zebra Angle data version in snapshot.')
            if version < 31 and (version == 30) != _uses_v30_data(manifest):
                raise ValueError('Invalid inserted spline point or Path Direction data version in snapshot.')
            if version < 32 and (version == 31) != _uses_v31_data(manifest):
                raise ValueError('Invalid spline end tangent or straight-edge Align data version in snapshot.')
            if version < 33 and (version == 32) != has_component_manifest(manifest, ('sheet_base_flange',)):
                raise ValueError('Invalid Sheet Metal Base Flange data version in snapshot.')
            if version < 34 and (version == 33) != has_component_manifest(manifest, ('plastic_screw_boss',)):
                raise ValueError('Invalid Screw Boss data version in snapshot.')
            if version < 35 and (version == 34) != has_component_manifest(manifest, ('sheet_edge_flange',)):
                raise ValueError('Invalid Sheet Metal Edge Flange data version in snapshot.')
            if version < 36 and (version == 35) != has_component_manifest(manifest, ('sheet_flat_pattern',)):
                raise ValueError('Invalid Sheet Metal Flat Pattern data version in snapshot.')
            meshes = mesh_manifest(manifest.get('meshes', []))
            mesh_entries = {mesh_entry(entry['id']) for entry in meshes}
            group_entries = {mesh_group_entry(entry['id']) for entry in meshes if entry.get('has_face_groups')}
            actual_mesh_entries = {entry.filename for entry in entries if entry.filename.startswith(('meshes/', 'mesh-groups/'))}
            declared = mesh_entries | group_entries
            if version < 37 and (version == 36) != bool(group_entries):
                raise ValueError('Invalid mesh face group data version in snapshot.')
            if (declared != actual_mesh_entries
                    or sum(archive.getinfo(name).file_size for name in declared) > MAX_MESH_BYTES + 8 * MAX_MESHES
                    or any(not 4 <= archive.getinfo(name).file_size <= 4 * MAX_TRIANGLES
                           or archive.getinfo(name).file_size % 4 for name in group_entries)):
                raise ValueError('Invalid or oversized embedded mesh geometry.')
            yield manifest, read, archive
    except (zipfile.BadZipFile, KeyError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError('Invalid or damaged model snapshot.') from exc


def _snapshot_current(manifest, read, archive):
    has_current = manifest.get('has_current', True)
    if type(has_current) is not bool or has_current != ('current.brep' in archive.namelist()):
        raise ValueError('Invalid current geometry in model snapshot.')
    return _read_shape(read('current.brep')) if has_current else None


def load_slicer_snapshot(path, *, include_appearance):
    """Read only the current geometry and the requested slicer metadata."""
    with _snapshot_archive(path) as (manifest, read, archive):
        current = _snapshot_current(manifest, read, archive)
        if current is None or not include_appearance:
            return current, [], [], None
        view = validate_document_view(manifest.get('view'))
        appearances = view.get('body_appearances', [])
        visibility = validate_visibility(manifest.get('visibility'))
        labels = visibility.get('body_labels', [])
        graph = None
        if manifest.get('feature_graph') is not None and (
            any(isinstance(entry['body'], str) for entry in appearances)
            or any('id' in entry for entry in labels)
        ):
            graph = FeatureGraph.from_data(manifest['feature_graph'])
        return current, appearances, labels, graph


def load_snapshot(path, include_planes=False, include_timeline=False, include_feature_graph=False,
                  include_graph_history=False, include_visibility=False, *, include_units=False,
                  include_sketch_draft=False, include_view=False, include_meshes=False, include_canvas_image=False):
    with _snapshot_archive(path) as (manifest, read, archive):
        plane_data = validate_planes(manifest.get('planes', []))
        current = _snapshot_current(manifest, read, archive)
        has_current = current is not None
        histories = []
        for name in ('undo', 'redo'):
            flags = manifest.get(name)
            if not isinstance(flags, list) or len(flags) > MAX_HISTORY or not all(type(x) is bool for x in flags):
                raise ValueError('Invalid model history.')
            histories.append([_read_shape(read(f'{name}/{i}.brep')) if present else None
                              for i, present in enumerate(flags)])
        timeline_data = validate_timeline(manifest.get('timeline'), len(histories[0]), len(histories[1]))
        graph = None
        graph_data = manifest.get('feature_graph')
        if graph_data is not None and (include_feature_graph or not has_current):
            graph = FeatureGraph.from_data(graph_data)
        draft = manifest.get('sketch_draft')
        if draft is not None and (include_sketch_draft or not has_current and graph is None):
            draft = validate_sketch_draft(draft, previous=graph)
        canvas = CanvasImage.load(manifest.get('canvas_image')) if include_canvas_image or not has_current else None
        if not has_current:
            if graph is not None and (graph.latest_solid is not None or any(histories)):
                raise ValueError('Inconsistent parametric document without a solid.')
            if (graph is None and draft is None and canvas is None and not manifest.get('meshes')
                    and not any(shape is not None for history in histories for shape in history)):
                raise ValueError('A snapshot without a solid must contain model history.')
        result = (current, histories[0], histories[1])
        if include_planes:
            result += (plane_data,)
        if include_timeline:
            result += (timeline_data,)
        if include_feature_graph:
            result += (graph,)
        if include_graph_history:
            result += (validate_graph_history(manifest.get('graph_history')),)
        if include_visibility:
            result += (validate_visibility(manifest['visibility']) if 'visibility' in manifest else None,)
        if include_units:
            result += (validate_units(manifest.get('units', 'mm')),)
        if include_sketch_draft:
            result += (draft,)
        if include_view:
            result += (validate_document_view(manifest.get('view')),)
        if include_meshes:
            result += (mesh_document(MeshBody(item['id'], item['name'],
                                             TriangleGeometry.unpack(read(mesh_entry(item['id']))), item['visible'],
                                             read(mesh_group_entry(item['id'])) if item.get('has_face_groups') else b'',
                                             MeshAttachment.from_payload(item['attachment']) if 'attachment' in item else None)
                                     for item in manifest.get('meshes', [])),)
        if include_canvas_image:
            result += (canvas,)
        return result
