"""Interactive picking and exact preview for Project to Surface."""
from copy import deepcopy
from dataclasses import dataclass

import build123d as cad
import numpy as np
from OCP.Standard import Standard_Failure

from UI.main.plate_section_witness_overlay import PlateSectionWitnessOverlay
from UI.main.cylinder_endpoint_witness_overlay import CylinderEndpointWitnessOverlay
from UI.model.cylinder_arc_clamp_link import CYLINDER_ARC_CLAMP_MODE
from UI.model.exact_revolution_plane_section import EXACT_REVOLUTION_PLANE_SECTION
from UI.model.tracked_closed_revolution_section import (TRACKED_CLOSED_REVOLUTION_SECTION,CLOSED_REVOLUTION_ANCHOR,resolve_closed_revolution_preview)
from UI.model.tracked_convex_interior_section import INTERIOR_REFERENCE_MODES,TRACKED_PARTITIONED_INTERIOR_SECTION
from UI.model.cylinder_axial_projection_link import (
    CYLINDER_AXIAL_RIM_WITNESS, axial_rim_role, resolve_axial_rim_review,
)
from UI.model.sketch_planar_spline_boundary_path import PLANAR_SPLINE_BOUNDARY_WITNESS
from UI.model.tracked_physical_seam_sections import (
    TRACKED_PHYSICAL_SEAM_SECTION, PHYSICAL_SEAM_JOINS, resolve_seam_chain_previews,
)
from UI.model.tracked_generic_trim_sections import (
    GENERIC_TRIM_ENDPOINTS, GENERIC_TRIM_PLATE_ELLIPSE, resolve_tracked_trim_preview, tracked_trim_end_descriptions, tracked_round_opening_descriptions,
)
from UI.main.spline_endpoint_witness_overlay import SplineEndpointWitnessOverlay
from UI.model.spline_section_boundary_identity import SPLINE_SECTION_BOUNDARY_IDENTITY
from UI.model.spline_section_outer_chamfer import SPLINE_SECTION_OUTER_CHAMFER
from UI.model.spline_section_endpoint_owners import (
    SPLINE_SECTION_ENDPOINT_OWNERS,resolve_spline_endpoint_preview,spline_endpoint_descriptions,
)

from UI.model.document_units import LENGTH_UNITS
from UI.model.exact_spline_plane_section import roles_can_pair, section_support_role, section_support_roles
from UI.model.exact_spline_spline_section import (
    DISTINCT_WEIGHT_SPLINE_MODES, MIXED_WEIGHT_SPLINE_MODES, SPLINE_SPLINE_SECTION_MODES,
    WEIGHTED_SPLINE_AXIS_SWITCH, WEIGHTED_SPLINE_SEAM_MODES,
)
from UI.model.exact_cylinder_rail_section import CYLINDER_RAIL_SECTION
from UI.model.exact_coaxial_round_section import COAXIAL_ROUND_SECTION
from UI.model.exact_toroidal_round_section import TOROIDAL_ROUND_SECTION
from UI.model.sketch_conic_sphere_band import CONIC_SPHERE_BAND_CLOSEST, SPHERE_CONIC_RIM_COVERAGE_MODES
from UI.model.sketch_tilted_ellipse_cone import (
    TILTED_ELLIPSE_CONE_INTERIOR_MODES, TILTED_ELLIPSE_CONE_MODES, TILTED_ELLIPSE_CONE_RIM_MODES,
    TILTED_ELLIPSE_CONE_SECTOR_CLOSEST, TILTED_ELLIPSE_CONE_SECTOR_START_RIM, TILTED_ELLIPSE_CONE_SECTOR_END_RIM,
    TILTED_ELLIPSE_CONE_SINGLE_SIDE_MODES,
)
from UI.model.sketch_conic_cone_rim import CONE_CONIC_RIM_MODES
from UI.model.sketch_tilted_ellipse_cylinder import TILTED_ELLIPSE_CYLINDER_MODES
from UI.model.sketch_conic_torus_rim import TORUS_CONIC_RIM_MODES
from UI.model.sketch_conic_sphere_sector import CONIC_SPHERE_SECTOR_CLOSEST
from UI.model.sketch_central_conic_sphere import CENTRAL_CONIC_SPHERE_CLOSEST
from UI.model.sketch_central_spline_sphere import (
    CENTRAL_SPLINE_SPHERE_CLOSEST, CENTRAL_SPLINE_SPHERE_SECTION_MODES, CENTRAL_SPLINE_SPHERE_TRIM_CLOSEST,
    CENTRAL_SPLINE_SPHERE_RIM_MODES, CENTRAL_SPLINE_SPHERE_UPPER_RIM_MODES,
    CENTRAL_SPLINE_SPHERE_MIXED, CENTRAL_SPLINE_SPHERE_SECTOR_MIXED, CENTRAL_SPLINE_SPHERE_MIXED_MODES,
)
from UI.model.exact_conic_rail_section import CONIC_RAIL_SECTION
from UI.model.tracked_generic_cylinder_rails import TRACKED_GENERIC_CYLINDER_RAILS
from UI.model.tracked_generic_spherical_arcs import TRACKED_GENERIC_SPHERICAL_ARCS
from UI.model.spherical_seam_normalization import SPHERICAL_SEAM_NORMALIZED_ARCS
from UI.model.exact_inclined_torus_section import (
    INCLINED_TORUS_SECTION, INCLINED_TORUS_CROSSING, INCLINED_TORUS_ONE_CONTACT, INCLINED_TORUS_TWO_OPEN_CONTACTS, INCLINED_TORUS_MIXED_CONTACTS, INCLINED_TORUS_MODES,
)
from UI.model.exact_torus_meridian_section import TORUS_MERIDIAN_ARCS_SECTION, TORUS_MERIDIAN_SECTION
from UI.model.exact_torus_axial_section import TORUS_AXIAL_ARCS_SECTION, TORUS_AXIAL_SECTION
from UI.model.project_to_surface import live_spherical_section_source, make_generic_closest_curve_projection
from UI.model.sketch_generic_trimmed_closest import (
    GENERIC_APPROXIMATE_CURVE_CLOSEST, GENERIC_APPROXIMATE_REFERENCE_ONLY,
)
from UI.model.exact_sphere_band_arcs import SPHERE_BAND_ARCS_SECTION
from UI.model.exact_sphere_pair_section import SPHERE_PAIR_ANCHOR, SPHERE_PAIR_SECTION
from UI.model.exact_spherical_patch_pair_section import SPHERICAL_PATCH_PAIR_SECTION
from UI.model.exact_sphere_sector_arcs import SPHERE_SECTOR_ARCS_SECTION
from UI.model.exact_sphere_plane_section import SPHERE_PLANE_ARCS_SECTION, SPHERE_PLANE_SECTION
from UI.model.exact_cylinder_opening_plane_section import (
    CYLINDER_OPENING_PLANE_SECTION, CYLINDER_SECTOR_OPENING_PLANE_SECTION,
)
from UI.model.cylinder_two_window_section_links import (
    TWO_WINDOW_PLATE_SECTION, TWO_WINDOW_SECTOR_SECTION, TWO_WINDOW_SECTION_MODES,
    check_two_window_section_repair, resolve_two_window_witnesses,
    two_window_section_support_role,
)
from UI.model.cone_window_section_links import (
    CONE_WINDOW_SECTION, CONE_TWO_WINDOW_SECTION, CONE_WINDOW_LINK_MODES,
    CONE_CLIPPED_WINDOW_SECTION, CONE_CLIPPED_TWO_WINDOW_SECTION, CONE_CLIPPED_WINDOW_MODES,
    check_cone_window_repair, cone_window_support_role, resolve_cone_window_witnesses,
)
from UI.model.plate_clipped_section_links import (
    PLATE_CLIPPED_SECTOR_SECTION, PLATE_END_OWNERS, check_plate_section_repair,
    plate_section_support_role, resolve_plate_cut_witness,
)
from UI.model.exact_cylinder_plane_section import CYLINDER_PLANE_SECTION
from UI.model.exact_cone_plane_ellipse import CONE_PLANE_ELLIPSE_SECTION
from UI.model.exact_open_cone_section import OPEN_CONE_SECTION
from UI.model.exact_cross_cylinder_section import (
    CROSS_CYLINDER_MODES, CROSS_CYLINDER_SECTION, OBLIQUE_CROSS_CYLINDER_SECTION,
)
from UI.model.exact_affine_sketch_section import (
    EXACT_COMPOSED_EXTRUDED_SECTION, EXACT_COMPOSED_SKETCH_SECTION, EXACT_NATIVE_CHART_EXTRUDED_SECTION,
    EXACT_REDUCED_EXTRUDED_SECTION, EXACT_REDUCED_SKETCH_SECTION,
    EXACT_ROUND_SLOT_EXTRUDED_SECTION, EXACT_STATION_EXTRUDED_MODES,
)
from UI.model.feature_graph import FeatureGraph
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.sketch_trimmed_round_closest import ROUND_PATCH_PROJECTION_MODES
from UI.model.sketch_projection_batch import ProjectionPairCache, review_projection_pairs
from UI.model.sketch_projection_support_overlay import (
    ProjectionDirectionWitnessOverlay, ProjectionSupportOverlay, ProjectionVectorArrow,
)
from UI.model.sketch_projection_direction import PROJECTION_DIRECTION_REFERENCE, resolve_projection_direction
from UI.model.sketch_piecewise_cylinder_closest import PIECEWISE_CYLINDER_CLOSEST
from UI.model.sketch_piecewise_cone_closest import PIECEWISE_CONE_CLOSEST
from UI.model.sketch_piecewise_sphere_closest import PIECEWISE_SPHERE_CLOSEST
from UI.model.sketch_piecewise_torus_closest import PIECEWISE_TORUS_ARC_CLOSEST, PIECEWISE_TORUS_CLOSEST
from UI.model.sketch_spline_meridian_closest import EQUATORIAL_SECTOR_MODES, SECTOR_SPLINE_MODES, MERIDIAN_RIM_SPLINE_ROLES
from UI.model.sketch_eccentric_planar_region import (
    ECCENTRIC_CONIC_CLOSEST, ECCENTRIC_PLANAR_MODES, ECCENTRIC_SEGMENT_CLOSEST, ECCENTRIC_SPLINE_CLOSEST,
)
from UI.model.sketch_cylinder_spatial_spline import (
    CYLINDER_SPATIAL_SPLINE_CLOSEST, CYLINDER_SPATIAL_SPLINE_CLAMP, CYLINDER_SPATIAL_SPLINE_TWO_RIMS,
    CYLINDER_WEIGHTED_SPATIAL_SPLINE, CYLINDER_SPATIAL_SPLINE_INTERIOR_MODES, CYLINDER_WEIGHTED_SPATIAL_CLAMP,
    CYLINDER_WEIGHTED_SPATIAL_TWO_RIMS, CYLINDER_WEIGHTED_SPATIAL_SIDE, CYLINDER_WEIGHTED_SPATIAL_TWO_SIDES,
    CYLINDER_WEIGHTED_SPATIAL_SIDE_RIM, CYLINDER_WEIGHTED_SPATIAL_CORNER,
    CYLINDER_CORNER_MODES, CYLINDER_WEIGHTED_EXTENDED_CORNER_MODES,
    CYLINDER_SPATIAL_SPLINE_SIDE, CYLINDER_SPATIAL_SPLINE_TWO_SIDES, CYLINDER_SPATIAL_SPLINE_SIDE_RIM, CYLINDER_SPATIAL_SPLINE_CORNER,
    CYLINDER_SPATIAL_SPLINE_TWO_CORNERS, CYLINDER_SPATIAL_SPLINE_CORNER_TWO_SIDES, CYLINDER_SPATIAL_SPLINE_CORNER_TWO_RIMS,
    CYLINDER_SPATIAL_SPLINE_MIXED_MODES,
)
from UI.model.sketch_spline_cylinder_side import SPLINE_CYLINDER_GENERATOR_MODES, SPLINE_CYLINDER_GENERATOR_START
from UI.model.sketch_spline_cylinder_rim import (
    SPLINE_CYLINDER_RIM_MODES, SPLINE_CYLINDER_UPPER_RIM,
    SPLINE_CYLINDER_SECTOR_UPPER_RIM, SPLINE_CYLINDER_SECTOR_LOWER_RIM, SPLINE_CYLINDER_SIDE_CLAMP_RECIPES,
    SPLINE_CYLINDER_BOTH_SIDES_RECIPES,
)
from UI.model.exact_paired_reversing_sketch_section import (
    EXACT_ALIGNED_PROJECTIVE_SKETCH_SECTION, EXACT_PIECEWISE_PROJECTIVE_SKETCH_SECTION, REVERSING_SKETCH_MODES,
)
from UI.model.exact_piecewise_projective_sketch_section import GUIDE_STATION_LAWS
from UI.model.exact_multi_reversing_sketch_section import EXACT_MULTI_PROJECTIVE_SKETCH_SECTION
from UI.model.exact_projective_reversing_sketch_section import EXACT_PROJECTIVE_REVERSING_SKETCH_SECTION
from UI.model.tracked_two_sketch_sections import TRACKED_TWO_SKETCH_SECTION
from UI.model.project_to_surface import (
    EXACT_SKETCH_PAIR_MODES,
    AFFINE_SPLINE_VECTOR_MODES, ANALYTIC_INTERSECTION_MODES, CIRCULAR_CLOSEST_MODES, ECCENTRIC_CIRCLE_CYLINDER_CLOSEST,
    EXACT_SPLINE_FACE_PAIR_MODES, EXACT_SPLINE_SECTION_MODES, ELLIPTICAL_CYLINDER_CLOSEST, ELLIPTICAL_CYLINDER_COVERAGE, ELLIPTICAL_SECTOR_COVERAGE,
    CONIC_CYLINDER_COVERAGE_MODES, SPLINE_CYLINDER_COVERAGE, SPLINE_SECTOR_COVERAGE, TILTED_ELLIPSE_CYLINDER_CLOSEST, TILTED_ELLIPSE_CYLINDER_SECTOR_CLOSEST, TILTED_ELLIPSE_SECTOR_SIDE_CLOSEST, TILTED_ELLIPSE_SECTOR_BOTH_SIDES_CLOSEST, TILTED_ELLIPSE_SECTOR_AXIAL_RIMS_CLOSEST, TILTED_ELLIPSE_SECTOR_CORNERS_CLOSEST, TILTED_ELLIPSE_CYLINDER_RIMS_CLOSEST, TILTED_CLOSED_ELLIPSE_CYLINDER_RIMS_CLOSEST, TILTED_ELLIPSE_SINGLE_RIM_MODES,
    CLOSEST_CYLINDER_TRIM, CLOSEST_CYLINDER_SECTOR_ARC, CLOSEST_SPATIAL_CYLINDER,
    ELLIPTIC_SPLINE_WITNESS, ELLIPTIC_SPLINE_MODES, ELLIPTIC_SPLINE_RIM_MODES,
    PLANAR_SPLINE_ELLIPTIC_CLOSEST, PLANAR_SPLINE_ELLIPTIC_RIM_CLOSEST,
    PLANAR_SPLINE_ELLIPTIC_KNOT_RIM_CLOSEST, PLANAR_SPLINE_ELLIPTIC_MULTI_RIM_CLOSEST,
    PLANAR_SPLINE_ELLIPTIC_INSIDE_RIM_CLOSEST, PLANAR_SPLINE_ELLIPTIC_ENDPOINT_RIM_CLOSEST,
    PLANAR_SPLINE_ELLIPTIC_TWO_ENDPOINT_RIMS_CLOSEST,
    PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_CLOSEST,
    LINEAR_CLOSEST_MODES, CIRCULAR_BOUNDARY_ROLE_MODES, PIECEWISE_ROUND_CLOSEST_MODES, SECTION_GROUP_MODES, SKEW_CURVE_MODES, VECTOR_ROUND_MODES, PLANAR_RECTANGLE_CLOSEST, PLANAR_DISK_CLOSEST, ELLIPTIC_CLOSEST_MODES, PLANAR_ELLIPTIC_DISK_CLOSEST, PLANAR_ELLIPTIC_OPENINGS_CLOSEST, PLANAR_ELLIPTIC_CONIC_OPENINGS_CLOSEST, PLANAR_CONVEX_CLOSEST, PLANAR_POLYGON_CLOSEST, PLANAR_ANNULUS_CLOSEST, PLANAR_CONIC_CONVEX_CLOSEST, PLANAR_CONIC_REGION_CLOSEST, PLANAR_CONIC_PIERCED_CLOSEST, PLANAR_SPLINE_CONVEX_CLOSEST, PLANAR_SPLINE_REGION_CLOSEST, PLANAR_SPLINE_PIERCED_CLOSEST, PLANAR_SEGMENT_PIERCED_CLOSEST, PLANAR_CONIC_ROUND_MODES, PLANAR_SPLINE_ROUND_MODES, TRANSVERSE_SPLINE_CYLINDER_MODES, ROUND_SPLINE_MODES,
    make_face_pair_intersection, make_sketch_curve_intersection, make_surface_projection, named_surface_projection_curves,
    named_surface_projection_lines, allowed_affine_spline_source, same_surface_projection,
)


@dataclass(frozen=True)
class SectionPreviewPiece:
    key: str
    native_type: str
    role: str
    length: float
    ring: str = ''
    source_end: str = ''
    axial_rim: str | None = None


@dataclass(frozen=True)
class SectionPreviewRow:
    key: str
    support: int
    branch: int
    closed: bool
    pieces: int
    length: float
    nesting_depth: int | None = None
    details: tuple[SectionPreviewPiece, ...] = ()
    source_number: int | None = None
    target_name: str = ''
    face_number: int | None = None
    analytic_role: str | None = None
    cylinder_corners: tuple[tuple[int, str], ...] = ()
    plate_cut_end: str | None = None
    spline_endpoints: tuple = ()
    preserve_opening_numbers: bool = False
    tracked_trim_ends: tuple = ()
    axial_rims: tuple[str, ...] = ()
    tracked_round_openings: tuple = ()
    tracked_ellipse_arc: bool = False
    tracked_periodic_seams: tuple = ()
    tracked_closed_seam: int | None = None
    tracked_interior_reference: bool = False
    tracked_partitioned_reference: bool = False


def ordered_opening_roles(roles):
    return tuple(sorted({role for role in roles if role.startswith('opening:')},
                        key=lambda role: tuple(map(int, role.split(':')[1:]))))


def _planar_role_colors(roles):
    palette = ('#49d1bb', '#ba95ec', '#a6cf63', '#ef92b1')
    opening = ordered_opening_roles(roles)
    colors = {role: palette[i % len(palette)] for i, role in enumerate(opening)}
    return {**colors, 'outer': '#f0a74c', 'ellipse_outer': '#f0a74c', 'projected': '#73aaf2', 'polygon': '#ecc668'}


from UI.model.sketch_projection_support import projection_support_faces, projection_support_shape


def straight_projection_source(mode):
    return mode in ('normal', 'vector', *LINEAR_CLOSEST_MODES, *ANALYTIC_INTERSECTION_MODES,
                    *VECTOR_ROUND_MODES, *EXACT_SPLINE_SECTION_MODES)


def available_projection_curves(sketch, mode=None):
    named = named_surface_projection_lines if straight_projection_source(mode) else named_surface_projection_curves
    curves = dict(named(sketch))
    if mode in AFFINE_SPLINE_VECTOR_MODES:
        curves = {name: edge for name, edge in curves.items()
                      if allowed_affine_spline_source(mode, edge)}
    if mode in (*TILTED_ELLIPSE_CONE_MODES, *TILTED_ELLIPSE_CYLINDER_MODES):
        return {name: edge for name, edge in curves.items() if edge.geom_type == cad.GeomType.ELLIPSE}
    if mode in CIRCULAR_CLOSEST_MODES:
        curve_types = ('CIRCLE','ELLIPSE') if mode in (*TORUS_CONIC_RIM_MODES, *CONE_CONIC_RIM_MODES, *SPHERE_CONIC_RIM_COVERAGE_MODES, CONIC_SPHERE_BAND_CLOSEST, CONIC_SPHERE_SECTOR_CLOSEST, CENTRAL_CONIC_SPHERE_CLOSEST, ECCENTRIC_CONIC_CLOSEST, PLANAR_CONIC_CONVEX_CLOSEST,PLANAR_CONIC_REGION_CLOSEST,PLANAR_CONIC_PIERCED_CLOSEST,*PLANAR_CONIC_ROUND_MODES) else (
            'ELLIPSE',) if mode in (ELLIPTICAL_CYLINDER_CLOSEST, ELLIPTICAL_CYLINDER_COVERAGE, ELLIPTICAL_SECTOR_COVERAGE) else ('CIRCLE',)
        curves = {name: edge for name, edge in curves.items() if edge.geom_type.name in curve_types}
    if mode in (ECCENTRIC_SPLINE_CLOSEST, *CENTRAL_SPLINE_SPHERE_SECTION_MODES, *ELLIPTIC_SPLINE_MODES, PLANAR_SPLINE_CONVEX_CLOSEST, PLANAR_SPLINE_REGION_CLOSEST, PLANAR_SPLINE_PIERCED_CLOSEST, *PLANAR_SPLINE_ROUND_MODES, *TRANSVERSE_SPLINE_CYLINDER_MODES, *SPLINE_CYLINDER_RIM_MODES, *SPLINE_CYLINDER_GENERATOR_MODES, *CYLINDER_SPATIAL_SPLINE_INTERIOR_MODES, *CYLINDER_SPATIAL_SPLINE_MIXED_MODES, *ROUND_SPLINE_MODES):
        curves={name:edge for name,edge in curves.items() if edge.geom_type.name in ('BEZIER','BSPLINE')}
    if mode in ('normal_curve', 'vector_curve', *SKEW_CURVE_MODES):
        curves = {name: edge for name, edge in curves.items() if edge.geom_type.name != 'LINE'}
    return curves


class SketchSurfaceProjectionSession:
    command = 'project_surface'
    max_target_faces = 12
    max_source_curves = 12
    max_batch_projections = 48

    def __init__(self, manager, source_id, target_id, settings, *, repair_id=None, sketch_pair=False, face_pair=False, translate=str, repair_face_kinds=None, target_catalog=None, direction_reference=None):
        self.manager = manager
        self.translate = translate
        self.source_id, self.target_id = source_id, target_id
        self.settings = settings
        self.direction_reference = direction_reference
        self.fixed_direction_reference = None
        self.repair_face_kinds = repair_face_kinds
        self.sketch_pair, self.face_pair = sketch_pair, face_pair
        graph = manager.history_edit_graph
        self.repair_id = repair_id
        self.target_catalog = dict(target_catalog or {})
        if repair_id is not None or sketch_pair or face_pair or target_id not in self.target_catalog:
            self.target_catalog.clear()
        self.target_review_callback = None
        self.target_outline = ProjectionSupportOverlay(manager)
        self.vector_arrow = ProjectionVectorArrow(manager)
        self.direction_witness = ProjectionDirectionWitnessOverlay(manager)
        self.direction_picker = None
        self.direction_pick_result = None
        self.direction_pick_state = None
        self.show_vector_arrow = False
        self.show_target_outlines = True
        self.focused_target = None
        self.keep_projection_link = True
        self.pair_review_callback = None
        self.pair_findings = ()
        self.excluded_pairs = set()
        self.pair_cache = ProjectionPairCache(self.max_batch_projections)
        self.multiple_sources = False
        self.selecting_sources = False
        self.sources = []
        self.edit_context = (graph, manager.history_edit_id)
        self.repair_context = (graph, manager.history_edit_id) if repair_id is not None else None
        self.original_mode = None
        self.original_planar_spline_boundary = None
        self.original_bounded_spline = False
        self.original_round_recipe = None
        self.original_elliptic_spline = None
        self.original_plate_section = None
        self.original_two_window_section = None
        self.original_cone_window_section = None
        self.original_round_slot_topology = None
        self.original_tracked_sketch = None
        self.original_sphere_pair = None
        self.original_corner_roles = None
        self.original_polygon_topology = None
        self.locked_section_source = None
        self.locked_section_index = None
        if repair_id is not None:
            feature = next((item for item in graph.features if item.id == manager.history_edit_id), None)
            original = next((link for link in feature.parameters.get('links', []) if link['id'] == repair_id), None)
            if not original or original['operation'] != self.command:
                raise ValueError('The surface projection is no longer available to relink.')
            self.original_mode = original['direction_mode']
            self.original_planar_spline_boundary = original.get(PLANAR_SPLINE_BOUNDARY_WITNESS)
            if self.original_mode in ELLIPTIC_SPLINE_MODES:
                self.original_elliptic_spline = deepcopy(original[ELLIPTIC_SPLINE_WITNESS])
            self.original_bounded_spline = any(
                key in original for key in (SPLINE_SECTION_OUTER_CHAMFER,SPLINE_SECTION_BOUNDARY_IDENTITY))
            if self.original_mode == PLATE_CLIPPED_SECTOR_SECTION:
                self.original_plate_section = deepcopy(original)
            if self.original_mode in TWO_WINDOW_SECTION_MODES:
                self.original_two_window_section = deepcopy(original)
            if self.original_mode in CONE_WINDOW_LINK_MODES:
                self.original_cone_window_section = deepcopy(original)
            if self.original_mode == EXACT_ROUND_SLOT_EXTRUDED_SECTION:
                self.original_round_slot_topology = deepcopy(original['section_topology'])
            if self.original_mode in (TRACKED_TWO_SKETCH_SECTION, *REVERSING_SKETCH_MODES):
                self.original_tracked_sketch = deepcopy((original['section_topology'], original['section_roles'],
                                                         original.get(GUIDE_STATION_LAWS)))
            if self.original_mode in (SPHERE_PAIR_SECTION, SPHERICAL_PATCH_PAIR_SECTION):
                self.original_sphere_pair = deepcopy({key: original[key] for key in (SPHERE_PAIR_ANCHOR, 'section_roles')})
            self.locked_section_index = live_spherical_section_source(graph, original)
            if self.locked_section_index is not None:
                if source_id != original['source_id']:
                    raise ValueError('Keep the original live face of the spherical section.')
                self.locked_section_source = original['source_face']
            self.original_corner_roles = deepcopy(original.get('section_corner_roles'))
            self.fixed_direction_reference = original.get(PROJECTION_DIRECTION_REFERENCE)
            if self.original_mode in (TRACKED_GENERIC_CYLINDER_RAILS, TRACKED_GENERIC_SPHERICAL_ARCS, SPHERICAL_SEAM_NORMALIZED_ARCS, WEIGHTED_SPLINE_AXIS_SWITCH, *CYLINDER_SPATIAL_SPLINE_MIXED_MODES, CYLINDER_OPENING_PLANE_SECTION, CYLINDER_SECTOR_OPENING_PLANE_SECTION, SPHERE_BAND_ARCS_SECTION, SPHERE_SECTOR_ARCS_SECTION, SPHERE_PLANE_ARCS_SECTION, TORUS_AXIAL_ARCS_SECTION, TORUS_MERIDIAN_ARCS_SECTION, *CENTRAL_SPLINE_SPHERE_MIXED_MODES, *PIECEWISE_ROUND_CLOSEST_MODES,
                                       *CIRCULAR_BOUNDARY_ROLE_MODES, *ELLIPTIC_CLOSEST_MODES,
                                       *SECTOR_SPLINE_MODES, *EQUATORIAL_SECTOR_MODES, *MERIDIAN_RIM_SPLINE_ROLES):
                self.original_round_recipe = deepcopy((original['section_topology'], original['section_roles'],
                                                       original.get('section_ring')))
            if self.original_mode in (*ECCENTRIC_PLANAR_MODES, PLANAR_SPLINE_REGION_CLOSEST, PLANAR_SPLINE_PIERCED_CLOSEST, PLANAR_SEGMENT_PIERCED_CLOSEST, PLANAR_CONIC_REGION_CLOSEST, PLANAR_CONIC_PIERCED_CLOSEST):
                self.original_polygon_topology = deepcopy(original['section_topology'])
        straight_only = straight_projection_source(self.original_mode)
        self.source_hint = ('Select a straight segment of the source sketch.' if straight_only
                            else 'Select a named curve from the source sketch.')
        self.source_mesh = self.source_actor = None
        self.lines = {} if face_pair else available_projection_curves(graph.results[source_id], self.original_mode)
        if not self.lines and not face_pair:
            raise ValueError('Choose an earlier sketch containing supported named curves.')
        if face_pair:
            self.source_hint = 'Select the first support face (blue).'
            self.source_mesh = b123d_to_pro_mesh(projection_support_shape(graph.results[source_id]))
            self.source_actor = manager.plotter.add_mesh(self.source_mesh, color='#467b9e', opacity=.32,
                                                         pickable=True, reset_camera=False, render=False)
        self.target_shape = graph.results[target_id]
        self.target_actors = {}
        self.target_actor = self.target_mesh = None
        if sketch_pair:
            targets = named_surface_projection_curves(self.target_shape)
            if not targets:
                raise ValueError('Choose a second earlier sketch containing supported named curves.')
            self.target_actors = {manager.draw_sketch_edge(edge, '#7761a0', 3): key for key, edge in targets}
        else:
            self.target_mesh = b123d_to_pro_mesh(projection_support_shape(self.target_shape))
            self.target_actor = manager.plotter.add_mesh(self.target_mesh, color='#7761a0' if face_pair else '#778a9b',
                                                         opacity=.35, pickable=not face_pair, reset_camera=False, render=False)
        self.actors = {manager.draw_sketch_edge(edge, '#436d83', 3): key for key, edge in self.lines.items()}
        self.source = self.face = self.preview_key = self.preview_link = None
        self.multiple_faces = False
        self.closest_guides = False
        self.faces = []
        self.preview_links = ()
        self.preview_geometry = ()
        self.preview = []
        self.section_actors = {}
        self.section_piece_actors = {}
        self.plate_section_candidates = {}
        self.plate_section_witness = PlateSectionWitnessOverlay(manager.plotter)
        self.two_window_candidates = {}
        self.two_window_witness = CylinderEndpointWitnessOverlay(manager.plotter)
        self.spline_endpoint_candidates = {}
        self.axial_rim_candidates = {}
        self.axial_rim_actors = []
        self.tracked_trim_candidates = {}
        self.spline_endpoint_witness = SplineEndpointWitnessOverlay(manager.plotter)
        self.review_rows = ()
        self.review_callback = None
        self.highlighted_section = None
        self.hovered_trim_section = None
        manager.refresh_camera_clipping()
        if self.locked_section_index is not None:
            self.source = self.locked_section_index
            self._face_pick_stage(True)
            self.status('Original spherical section face retained. Pick the replacement second face.')
        else:
            self.status('Select a curve from the first sketch (blue).' if sketch_pair else self.source_hint)
        manager.plotter.render()

    def status(self, message):
        self.manager.status_callback(self.translate(message))

    def set_review_callback(self, callback):
        self.review_callback = callback
        callback(self.review_rows)

    def set_pair_review_callback(self, callback):
        self.pair_review_callback = callback
        callback(self.pair_findings)

    def _active_sources(self):
        if self.multiple_sources:
            return tuple(self.sources)
        return () if self.source is None else (self.source,)

    def _active_faces(self):
        if self.multiple_faces:
            return tuple(self.faces)
        return () if self.face is None else (self.face,)

    def _prune_excluded_pairs(self):
        sources = self._active_sources()
        targets = tuple(self._face_feature(face) for face in self._active_faces())
        clear = {key for key in self.excluded_pairs if key[0] not in sources or key[1:] not in targets}
        self.excluded_pairs.difference_update(clear)

    def set_projection_pair_included(self, key, included):
        if (self.edit_context != (self.manager.history_edit_graph, self.manager.history_edit_id)
                or self.direction_picker is not None or type(included) is not bool
                or not any(row.key == key for row in self.pair_findings)):
            return False
        if included:
            self.excluded_pairs.discard(key)
        else:
            self.excluded_pairs.add(key)
        self._preview_faces(self._active_faces())
        return True

    def set_projection_pair_scope(self, scope, focus=None):
        if (self.edit_context != (self.manager.history_edit_graph, self.manager.history_edit_id)
                or self.direction_picker is not None or not self.pair_findings):
            return False
        keys = {row.key for row in self.pair_findings}
        if scope == 'all':
            unwanted = set()
        elif scope == 'source' and focus in keys:
            unwanted = {key for key in keys if key[0] != focus[0]}
        elif scope == 'face' and focus in keys:
            unwanted = {key for key in keys if key[1:] != focus[1:]}
        else:
            return False
        self.excluded_pairs = unwanted
        self._preview_faces(self._active_faces())
        return True

    def _review_pairs(self, findings):
        if findings == self.pair_findings:
            return
        self.pair_findings = findings
        if self.pair_review_callback is not None:
            self.pair_review_callback(findings)

    def _review(self, rows):
        self.review_rows = tuple(rows)
        if self.review_callback is not None:
            self.review_callback(self.review_rows)

    def _clear_axial_rim_actors(self):
        for actor in self.axial_rim_actors:
            self.manager.plotter.remove_actor(actor, render=False)
        self.axial_rim_actors.clear()

    def highlight_section(self, key, *, render=True):
        selected_actors = self.section_actors.get(key) or self.section_piece_actors.get(key)
        selected = key if selected_actors else None
        graph = self.manager.history_edit_graph
        current = self.edit_context == (graph,self.manager.history_edit_id)
        if selected == self.highlighted_section and current:
            return
        self.highlighted_section = selected
        self._clear_axial_rim_actors()
        if current and selected in self.axial_rim_candidates:
            link, roles = self.axial_rim_candidates[selected]
            try:
                for role, edge in resolve_axial_rim_review(graph, link, roles):
                    color = '#ffd477' if role == 'rim-lower' else '#68dce9'
                    actor = self.manager.draw_sketch_edge(edge, color, 3, pickable=False)
                    actor.UseBoundsOff()
                    self.axial_rim_actors.append(actor)
            except (ValueError, RuntimeError, KeyError, IndexError, Standard_Failure):
                self._clear_axial_rim_actors()
        self.plate_section_witness.clear()
        self.two_window_witness.clear()
        self.spline_endpoint_witness.clear()
        if current and selected in self.spline_endpoint_candidates:
            link,branch,geometry = self.spline_endpoint_candidates[selected]
            try:
                self.spline_endpoint_witness.show(resolve_spline_endpoint_preview(graph,link,branch,geometry))
            except (ValueError,RuntimeError,IndexError,Standard_Failure):
                self.spline_endpoint_witness.clear()
        if current and selected in self.tracked_trim_candidates:
            link, branch, geometry = self.tracked_trim_candidates[selected]
            try:
                if link['direction_mode'] == TRACKED_CLOSED_REVOLUTION_SECTION:
                    point,seam=resolve_closed_revolution_preview(graph,link,geometry)
                    self.spline_endpoint_witness.show_closed_anchor(point,seam)
                elif link['direction_mode'] == TRACKED_PHYSICAL_SEAM_SECTION:
                    ends, joins = resolve_seam_chain_previews(graph, link, geometry, include_joins=True)[branch - 1]
                    self.spline_endpoint_witness.show(ends, joins=joins)
                else:
                    self.spline_endpoint_witness.show(resolve_tracked_trim_preview(graph, link, branch, geometry))
            except (ValueError, RuntimeError, IndexError, Standard_Failure):
                self.spline_endpoint_witness.clear()
        if current and selected in self.two_window_candidates:
            link, branch, arc = self.two_window_candidates[selected]
            try:
                resolve = (resolve_cone_window_witnesses if link['direction_mode'] in CONE_WINDOW_LINK_MODES
                           else resolve_two_window_witnesses)
                self.two_window_witness.show(resolve(graph,link,branch,arc))
            except (ValueError,RuntimeError,IndexError,Standard_Failure):
                self.two_window_witness.clear()
        if current and selected in self.plate_section_candidates:
            link, slot, arc = self.plate_section_candidates[selected]
            try:
                self.plate_section_witness.show(resolve_plate_cut_witness(graph,link,slot,arc))
            except (ValueError,RuntimeError,IndexError,Standard_Failure):
                # The optional diagnostic must not block ordinary arc review.
                self.plate_section_witness.clear()
        self._style_section_rows(render=render)

    def hover_trim_section(self, key):
        current = self.edit_context == (self.manager.history_edit_graph, self.manager.history_edit_id)
        hovered = key if current and key in self.tracked_trim_candidates else None
        if hovered != self.hovered_trim_section:
            self.hovered_trim_section = hovered
            self._style_section_rows(render=True)

    def _style_section_rows(self, *, render):
        selected = self.section_actors.get(self.highlighted_section) or self.section_piece_actors.get(
            self.highlighted_section)
        hover = self.section_actors.get(self.hovered_trim_section)
        for actors in self.section_actors.values():
            for actor in actors:
                picked = selected is not None and any(actor is item for item in selected)
                pointed = hover is not None and any(actor is item for item in hover)
                if picked or selected is None and hover is None:
                    width, opacity = 5, 1.
                elif pointed:
                    width, opacity = 4, .72
                else:
                    width, opacity = 3, .24
                actor.GetProperty().SetLineWidth(width)
                actor.GetProperty().SetOpacity(opacity)
        if render and self.section_actors:
            self.manager.plotter.render()

    def clear_preview(self, render=True, *, notify_review=True, notify_pairs=True):
        for actor in self.preview:
            self.manager.plotter.remove_actor(actor, render=False)
        changed = bool(self.preview or self.plate_section_witness.actors or self.two_window_witness.actors
                       or self.spline_endpoint_witness.actors or self.axial_rim_actors)
        self._clear_axial_rim_actors()
        self.axial_rim_candidates.clear()
        self.spline_endpoint_witness.clear()
        self.spline_endpoint_candidates.clear()
        self.tracked_trim_candidates.clear()
        self.two_window_witness.clear()
        self.two_window_candidates.clear()
        self.plate_section_witness.clear()
        self.plate_section_candidates.clear()
        self.preview.clear()
        self.section_actors.clear()
        self.section_piece_actors.clear()
        self.highlighted_section = self.hovered_trim_section = None
        if notify_review:
            self._review(())
        if notify_pairs:
            self._review_pairs(())
        self.preview_key = self.preview_link = None
        self.preview_links = ()
        self.preview_geometry = ()
        if render and changed:
            self.manager.plotter.render()

    def close(self):
        self.cancel_model_direction_pick()
        self.pair_cache.reset()
        self.direction_witness.clear(render=False)
        self.vector_arrow.clear(render=False)
        self.target_outline.clear(render=False)
        self.clear_preview(render=False)
        target = self.target_actors if self.sketch_pair else (self.target_actor,)
        source = (self.source_actor,) if self.face_pair else tuple(self.actors)
        for actor in (*source, *target):
            self.manager.plotter.remove_actor(actor, render=False)
        self.manager.plotter.render()

    def _picked_source(self):
        if self.face_pair:
            return self._pick_mesh_face(self.source_actor, self.source_mesh)
        picker = self.manager._pick_actor(self.actors, tolerance=.008)
        return self.actors.get(picker.GetActor()) if picker is not None else None

    def _pick_mesh_face(self, actor, mesh):
        picker = self.manager._pick_actor([actor], tolerance=.006)
        if picker is not None and 0 <= picker.GetCellId() < mesh.n_cells:
            return int(mesh.cell_data['face_id'][picker.GetCellId()])
        return None

    def _picked_face(self):
        return self._pick_mesh_face(self.target_actor, self.target_mesh)

    def _face_pick_stage(self, second):
        if self.face_pair:
            self.source_actor.SetPickable(not second)
            self.target_actor.SetPickable(second)

    def _outline_source(self, face_index):
        face = projection_support_faces(self.manager.history_edit_graph.results[self.source_id])[face_index]
        return tuple(self.manager.draw_sketch_edge(edge, '#549bad', 4, pickable=False)
                     for edge in face.edges())

    def _picked_target(self):
        if not self.sketch_pair:
            return self._picked_face()
        picker = self.manager._pick_actor(self.target_actors, tolerance=.008)
        return self.target_actors.get(picker.GetActor()) if picker is not None else None

    @property
    def cross_feature_targets(self):
        return self.multiple_faces and len(self.target_catalog) > 1

    def set_projection_link(self, enabled):
        mode=self.settings()[0]
        if (self.repair_id is not None or self.sketch_pair or self.face_pair
                or mode not in ('normal','vector','closest',GENERIC_APPROXIMATE_CURVE_CLOSEST)
                or mode == GENERIC_APPROXIMATE_CURVE_CLOSEST and not enabled):
            return False
        enabled = bool(enabled)
        if enabled == self.keep_projection_link:
            return True
        self.keep_projection_link = enabled
        self.hover()
        return True

    def start_model_direction_pick(self, feature_id, kind, accept, active=None):
        from UI.model.sketch_projection_direction_picker import SketchProjectionDirectionPicker

        manager = self.manager
        graph = manager.history_edit_graph
        if (self.edit_context != (graph, manager.history_edit_id)
                or self.settings()[0] != 'vector' or self.repair_id is not None
                or self.sketch_pair or self.face_pair or kind not in ('model_face', 'model_edge')):
            return False
        earlier = []
        for step in graph.features:
            if step.id == manager.history_edit_id:
                break
            earlier.append(step.id)
        if feature_id not in earlier:
            self.status('Choose a native face or edge on the earlier model feature.')
            return False
        self.cancel_model_direction_pick()
        try:
            self.direction_picker = SketchProjectionDirectionPicker(manager, feature_id, graph.results.get(feature_id), kind)
        except (ValueError, RuntimeError) as exc:
            self.status(str(exc))
            return False
        self.direction_pick_result = accept
        self.direction_pick_state = active
        if active is not None:
            active(True)
        self.status('Pick a planar face for its normal.' if kind == 'model_face'
                    else 'Pick a straight edge for its direction.')
        return True

    def cancel_model_direction_pick(self):
        if self.direction_picker is None:
            return False
        picker, self.direction_picker = self.direction_picker, None
        picker.close()
        callback, self.direction_pick_state = self.direction_pick_state, None
        self.direction_pick_result = None
        if callback is not None:
            callback(False)
        return True

    def _apply_model_direction_pick(self):
        picker = self.direction_picker
        if (index := picker.picked()) is None:
            return False
        accept = self.direction_pick_result
        feature, kind = picker.feature_id, picker.kind
        self.cancel_model_direction_pick()
        if accept(feature, kind, index):
            self.refresh_preview()
            self.status('Model direction selected. Apply only when the projection preview is ready.')
        return False

    def set_vector_arrow(self, enabled):
        self.show_vector_arrow = bool(enabled)
        self._refresh_vector_arrow()

    def _refresh_vector_arrow(self):
        graph = self.manager.history_edit_graph
        if self.edit_context != (graph, self.manager.history_edit_id):
            self.direction_witness.clear()
            self.vector_arrow.clear()
            return
        mode, vector = self.settings()
        reference = (self.fixed_direction_reference or (self.direction_reference() if self.direction_reference else None)
                     if mode == 'vector' else None)
        if self.show_vector_arrow and reference and reference.get('model') is not None:
            self.direction_witness.refresh(reference['feature_id'], reference['sense'], reference['model'], graph)
        else:
            self.direction_witness.clear()
        edge = self.lines.get(self.source)
        if not self.show_vector_arrow or mode != 'vector' or edge is None or self.selecting_sources:
            self.vector_arrow.clear()
            return
        try:
            if reference is not None:
                vector = resolve_projection_direction(reference, graph.results, graph.body_names)
            else:
                if vector is None or cad.Vector(vector).length <= 1.e-8:
                    self.vector_arrow.clear()
                    return
        except (TypeError, ValueError, RuntimeError):
            self.vector_arrow.clear()
            return
        self.vector_arrow.refresh(edge, vector)

    def _target_choice(self, face):
        return (self.target_id, face) if self.cross_feature_targets else face

    def _face_feature(self, choice):
        if isinstance(choice, tuple):
            return choice
        return self.target_id, choice

    def set_target_review_callback(self, callback):
        self.target_review_callback = callback
        self._publish_targets()

    def _publish_targets(self):
        self._prune_excluded_pairs()
        if self.focused_target not in self.faces:
            self.focused_target = None
        if self.target_review_callback is not None:
            self.target_review_callback(tuple(self.faces if self.cross_feature_targets else ()))
        self._refresh_target_outlines()

    def _refresh_target_outlines(self, hovered=None):
        if (not self.show_target_outlines or not self.cross_feature_targets
                or self.edit_context != (self.manager.history_edit_graph, self.manager.history_edit_id)):
            self.target_outline.clear()
            return
        if self.source is None or self.selecting_sources:
            hovered = None
        focus = self.focused_target if self.focused_target in self.faces else None
        choices = tuple(self.faces)
        if not choices and hovered is None:
            self.target_outline.clear()
            return
        self.target_outline.refresh(self.manager.history_edit_graph, choices, self.target_id, focus=focus, hover=hovered)

    def focus_target_face(self, choice):
        selected = choice if choice in self.faces else None
        if self.focused_target != selected:
            self.focused_target = selected
            self._refresh_target_outlines()

    def set_target_outlines(self, enabled):
        self.show_target_outlines = bool(enabled)
        self._refresh_target_outlines()

    def set_target_feature(self, feature_id):
        if (not self.cross_feature_targets or feature_id not in self.target_catalog
                or self.edit_context != (self.manager.history_edit_graph, self.manager.history_edit_id)):
            return False
        if feature_id == self.target_id:
            return True
        graph = self.manager.history_edit_graph
        shape = graph.results.get(feature_id)
        support = projection_support_shape(shape)
        if support is None:
            self.status('The selected target no longer has a projectable face.')
            return False
        try:
            mesh = b123d_to_pro_mesh(support)
            actor = self.manager.plotter.add_mesh(mesh, color='#778a9b', opacity=.35,
                                                  pickable=True, reset_camera=False, render=False)
        except (ValueError, RuntimeError) as exc:
            self.status(str(exc))
            return False
        self.manager.plotter.remove_actor(self.target_actor, render=False)
        self.target_id, self.target_shape = feature_id, shape
        self.target_mesh, self.target_actor = mesh, actor
        self._refresh_target_outlines()
        self.manager.refresh_camera_clipping()
        self.preview_key = None
        self.hover()
        self.manager.plotter.render()
        return True

    def remove_target_face(self, choice):
        if (not self.cross_feature_targets or choice not in self.faces
                or self.edit_context != (self.manager.history_edit_graph, self.manager.history_edit_id)):
            return False
        self.faces.remove(choice)
        self._publish_targets()
        self._preview_faces(tuple(self.faces))
        return True

    def clear_target_faces(self):
        if (not self.cross_feature_targets or
                self.edit_context != (self.manager.history_edit_graph, self.manager.history_edit_id)):
            return False
        self.faces.clear()
        self._publish_targets()
        self._preview_faces(())
        return True

    def _build_link(self, face, graph, mode, vector, *, source=None):
        source = self.source if source is None else source
        if self.face_pair:
            link, geometry = make_face_pair_intersection(
                self.source_id, graph.results[self.source_id], graph.body_names.get(self.source_id), source,
                self.target_id, graph.results[self.target_id], graph.body_names.get(self.target_id), face,
                link_id=self.repair_id, exact_spline=mode == 'intersection_exact_spline_pair',
                exact_extruded=mode == 'intersection_exact_extruded_pair',
                exact_cylinder=mode == CYLINDER_RAIL_SECTION,
                exact_coaxial=mode == COAXIAL_ROUND_SECTION,
                exact_toroidal=mode == TOROIDAL_ROUND_SECTION,
                exact_cross=mode == CROSS_CYLINDER_SECTION,
                exact_oblique_cross=mode == OBLIQUE_CROSS_CYLINDER_SECTION,
                exact_conic=mode == CONIC_RAIL_SECTION,
                exact_open_cone=mode == OPEN_CONE_SECTION,
                exact_inclined_torus=mode == INCLINED_TORUS_SECTION,
                exact_inclined_torus_crossing=mode == INCLINED_TORUS_CROSSING,
                exact_inclined_torus_one_contact=mode == INCLINED_TORUS_ONE_CONTACT,
                exact_inclined_torus_two_open_contacts=mode == INCLINED_TORUS_TWO_OPEN_CONTACTS,
                exact_inclined_torus_mixed_contacts=mode == INCLINED_TORUS_MIXED_CONTACTS,
                exact_torus_meridian=mode == TORUS_MERIDIAN_SECTION,
                exact_torus_axial=mode == TORUS_AXIAL_SECTION,
                exact_torus_axial_arcs=mode == TORUS_AXIAL_ARCS_SECTION,
                exact_torus_meridian_arcs=mode == TORUS_MERIDIAN_ARCS_SECTION,
                exact_sphere_plane=mode == SPHERE_PLANE_SECTION,
                exact_sphere_plane_arcs=mode == SPHERE_PLANE_ARCS_SECTION,
                exact_sphere_sector_arcs=mode == SPHERE_SECTOR_ARCS_SECTION,
                exact_sphere_band_arcs=mode == SPHERE_BAND_ARCS_SECTION,
                exact_sphere_pair=mode == SPHERE_PAIR_SECTION,
                exact_spherical_patch_pair=mode == SPHERICAL_PATCH_PAIR_SECTION,
                preserve_sphere_pair=self.original_sphere_pair,
                exact_cylinder_plane=mode == CYLINDER_PLANE_SECTION,
                exact_revolution_plane=mode == EXACT_REVOLUTION_PLANE_SECTION,
                exact_cylinder_opening_plane=mode == CYLINDER_OPENING_PLANE_SECTION,
                exact_cylinder_sector_opening_plane=mode == CYLINDER_SECTOR_OPENING_PLANE_SECTION,
                exact_plate_clipped_sector=mode == PLATE_CLIPPED_SECTOR_SECTION,
                exact_two_window_sector=mode == TWO_WINDOW_SECTOR_SECTION,
                exact_two_window_plate=mode == TWO_WINDOW_PLATE_SECTION,
                exact_cone_window=mode == CONE_WINDOW_SECTION,
                exact_cone_two_window=mode == CONE_TWO_WINDOW_SECTION,
                exact_cone_clipped_window=mode == CONE_CLIPPED_WINDOW_SECTION,
                exact_cone_clipped_two_window=mode == CONE_CLIPPED_TWO_WINDOW_SECTION,
                exact_cone_ellipse=mode == CONE_PLANE_ELLIPSE_SECTION,
                locked_sphere_plane_source=self.locked_section_source,
                preserve_exact_extruded=self.original_mode if self.original_mode in EXACT_STATION_EXTRUDED_MODES else None,
                preserve_round_slot_topology=self.original_round_slot_topology,
                exact_spline_spline=mode in SPLINE_SPLINE_SECTION_MODES,
                preserve_spline_spline=self.original_mode if self.original_mode in SPLINE_SPLINE_SECTION_MODES else None,
                preserve_exact_pair=self.original_mode if self.original_mode in EXACT_SPLINE_FACE_PAIR_MODES else None,
                preserve_tracked_rail_order=(self.original_round_recipe[1]
                                            if self.original_mode == TRACKED_GENERIC_CYLINDER_RAILS else None),
                preserve_tracked_spherical_order=(self.original_round_recipe[1]
                    if self.original_mode == TRACKED_GENERIC_SPHERICAL_ARCS else None),
                normalize_spherical_seams=mode == SPHERICAL_SEAM_NORMALIZED_ARCS,
                preserve_normalized_spherical_order=(self.original_round_recipe[1]
                    if self.original_mode == SPHERICAL_SEAM_NORMALIZED_ARCS else None))
            if self.original_mode in TWO_WINDOW_SECTION_MODES:
                check_two_window_section_repair(graph, self.original_two_window_section, link)
            if self.original_cone_window_section is not None:
                check_cone_window_repair(graph,self.original_cone_window_section,link,geometry)
            if self.original_plate_section is not None:
                if mode != PLATE_CLIPPED_SECTOR_SECTION or any(
                        self.original_plate_section[key] != link[key] for key in ('section_topology', 'section_roles')):
                    raise ValueError('Relink must preserve the original sector sides and window rims for all three arcs.')
                check_plate_section_repair(graph, self.original_plate_section, link)
            if (self.original_mode == CYLINDER_OPENING_PLANE_SECTION
                    and self.original_round_recipe != (link.get('section_topology'), link.get('section_roles'), None)):
                raise ValueError('Relink must retain the original cylinder window rim ownership.')
            if (self.original_mode == CYLINDER_SECTOR_OPENING_PLANE_SECTION
                    and self.original_round_recipe != (link.get('section_topology'), link.get('section_roles'), None)):
                raise ValueError('Relink must preserve the original sector sides and window rims for all three arcs.')
            if (self.original_mode in (SPHERE_BAND_ARCS_SECTION, SPHERE_SECTOR_ARCS_SECTION, SPHERE_PLANE_ARCS_SECTION, TORUS_AXIAL_ARCS_SECTION, TORUS_MERIDIAN_ARCS_SECTION)
                    and self.original_round_recipe != (link.get('section_topology'), link.get('section_roles'), None)):
                raise ValueError('Relink must preserve the split circular section sectors.')
            if (self.original_mode == WEIGHTED_SPLINE_AXIS_SWITCH
                    and self.original_round_recipe != (link.get('section_topology'),link.get('section_roles'),None)):
                raise ValueError('Relink must preserve the reviewed weighted spline axis routes.')
            if self.original_bounded_spline:
                from UI.model.sketch_lost_projections import check_lost_relink_pick

                # A physically valid alternative section is not a valid
                # repair unless its original trim owners still match.
                check_lost_relink_pick(graph,self.manager.history_edit_id,self.repair_id,link,geometry)
            return link, geometry
        if self.sketch_pair:
            tracked = mode == 'intersection_tracked_sketch' or self.original_mode == TRACKED_TWO_SKETCH_SECTION
            link, geometry = make_sketch_curve_intersection(
                self.source_id, graph.results[self.source_id], source,
                self.target_id, graph.results[self.target_id], face, link_id=self.repair_id,
                all_pieces=mode == 'intersection_group' or tracked,
                exact_affine=mode == 'intersection_exact_affine_sketch',
                preserve_exact_mode=self.original_mode if self.original_mode in EXACT_SKETCH_PAIR_MODES else None,
                tracked_boundaries=tracked)
            if (self.original_tracked_sketch is not None
                    and self.original_tracked_sketch != (link['section_topology'], link['section_roles'],
                                                      link.get(GUIDE_STATION_LAWS))):
                raise ValueError('The replacement must retain the same directed finite guide crossings.'
                                 if self.original_mode in REVERSING_SKETCH_MODES
                                 else 'The replacement must retain the same authored sketch boundaries.')
            return link, geometry
        target_id, face = self._face_feature(face)
        if mode == GENERIC_APPROXIMATE_CURVE_CLOSEST:
            if not self.keep_projection_link or self.repair_id is not None:
                raise ValueError(GENERIC_APPROXIMATE_REFERENCE_ONLY)
            return make_generic_closest_curve_projection(
                self.source_id,graph.results[self.source_id],source,target_id,
                graph.results[target_id],face,graph.body_names.get(target_id),tolerance=vector,allow_periodic=True)
        reference = None
        if mode == 'vector':
            reference = self.fixed_direction_reference or (self.direction_reference() if self.direction_reference else None)
            if reference is not None:
                vector = resolve_projection_direction(reference, graph.results, graph.body_names)
        link, geometry = make_surface_projection(
            self.source_id, graph.results[self.source_id], source,
            target_id, graph.results[target_id], face, graph.body_names.get(target_id), vector,
            closest=mode == 'closest', intersection=mode in ('intersection', 'intersection_curtain', 'intersection_group', 'intersection_exact_spline'), link_id=self.repair_id,
            all_pieces=mode == 'intersection_group',
            exact_spline_section=mode == 'intersection_exact_spline',
            preserve_exact_section=self.original_mode if self.original_mode in EXACT_SPLINE_SECTION_MODES else None,
            use_curtain=mode == 'intersection_curtain', preserve_skew=self.original_mode in SKEW_CURVE_MODES,
            preserve_trim=self.original_mode == CLOSEST_CYLINDER_TRIM,
            preserve_planar_spline_boundary=self.original_planar_spline_boundary,
            preserve_sector_arc=self.original_mode == CLOSEST_CYLINDER_SECTOR_ARC,
            preserve_spatial=self.original_mode == CLOSEST_SPATIAL_CYLINDER,
            preserve_piecewise_cylinder=self.original_mode == PIECEWISE_CYLINDER_CLOSEST,
            preserve_piecewise_cone=self.original_mode == PIECEWISE_CONE_CLOSEST,
            preserve_piecewise_sphere=self.original_mode == PIECEWISE_SPHERE_CLOSEST,
            preserve_central_sphere_conic=self.original_mode == CENTRAL_CONIC_SPHERE_CLOSEST,
            preserve_central_sphere_spline=self.original_mode == CENTRAL_SPLINE_SPHERE_CLOSEST,
            preserve_central_sphere_spline_trim=self.original_mode == CENTRAL_SPLINE_SPHERE_TRIM_CLOSEST,
            preserve_central_sphere_spline_rim=self.original_mode if self.original_mode in CENTRAL_SPLINE_SPHERE_RIM_MODES else None,
            preserve_central_sphere_spline_mixed=self.original_mode == CENTRAL_SPLINE_SPHERE_MIXED,
            preserve_central_sphere_spline_sector_mixed=self.original_mode == CENTRAL_SPLINE_SPHERE_SECTOR_MIXED,
            preserve_sphere_sector_conic=self.original_mode == CONIC_SPHERE_SECTOR_CLOSEST,
            preserve_sphere_band_conic=self.original_mode == CONIC_SPHERE_BAND_CLOSEST,
            preserve_sphere_rim_coverage=self.original_mode if self.original_mode in SPHERE_CONIC_RIM_COVERAGE_MODES else None,
            preserve_tilted_cone=self.original_mode if self.original_mode in TILTED_ELLIPSE_CONE_MODES else None,
            preserve_cone_rim=self.original_mode if self.original_mode in CONE_CONIC_RIM_MODES else None,
            preserve_torus_rim=self.original_mode if self.original_mode in TORUS_CONIC_RIM_MODES else None,
            preserve_piecewise_torus=self.original_mode == PIECEWISE_TORUS_CLOSEST,
            preserve_piecewise_torus_arc=self.original_mode == PIECEWISE_TORUS_ARC_CLOSEST,
            preserve_eccentric=self.original_mode == ECCENTRIC_CIRCLE_CYLINDER_CLOSEST,
            preserve_conic_coverage=self.original_mode if self.original_mode in CONIC_CYLINDER_COVERAGE_MODES else None,
            preserve_tilted_ellipse=self.original_mode == TILTED_ELLIPSE_CYLINDER_CLOSEST,
            preserve_tilted_ellipse_sector=self.original_mode == TILTED_ELLIPSE_CYLINDER_SECTOR_CLOSEST,
            preserve_tilted_ellipse_sector_side=self.original_mode == TILTED_ELLIPSE_SECTOR_SIDE_CLOSEST,
            preserve_tilted_both_sector_sides=self.original_mode == TILTED_ELLIPSE_SECTOR_BOTH_SIDES_CLOSEST,
            preserve_tilted_sector_axial_rims=self.original_mode == TILTED_ELLIPSE_SECTOR_AXIAL_RIMS_CLOSEST,
            preserve_tilted_sector_corners=self.original_mode == TILTED_ELLIPSE_SECTOR_CORNERS_CLOSEST,
            preserve_tilted_ellipse_rims=self.original_mode == TILTED_ELLIPSE_CYLINDER_RIMS_CLOSEST,
            preserve_closed_tilted_ellipse_rims=self.original_mode == TILTED_CLOSED_ELLIPSE_CYLINDER_RIMS_CLOSEST,
            preserve_tilted_single_rim=self.original_mode if self.original_mode in TILTED_ELLIPSE_SINGLE_RIM_MODES else None,
            preserve_rectangle=self.original_mode == PLANAR_RECTANGLE_CLOSEST,
            preserve_disk=self.original_mode == PLANAR_DISK_CLOSEST,
            preserve_elliptic_disk=self.original_mode == PLANAR_ELLIPTIC_DISK_CLOSEST,
            preserve_elliptic_openings=self.original_mode == PLANAR_ELLIPTIC_OPENINGS_CLOSEST,
            preserve_conic_elliptic_openings=self.original_mode == PLANAR_ELLIPTIC_CONIC_OPENINGS_CLOSEST,
            preserve_convex=self.original_mode == PLANAR_CONVEX_CLOSEST,
            preserve_conic_convex=self.original_mode==PLANAR_CONIC_CONVEX_CLOSEST,
            preserve_conic_region=self.original_mode==PLANAR_CONIC_REGION_CLOSEST,
            preserve_conic_pierced=self.original_mode==PLANAR_CONIC_PIERCED_CLOSEST,
            preserve_conic_round=self.original_mode if self.original_mode in PLANAR_CONIC_ROUND_MODES else None,
            preserve_spline_elliptic=self.original_mode == PLANAR_SPLINE_ELLIPTIC_CLOSEST,
            preserve_spline_elliptic_rim=self.original_mode == PLANAR_SPLINE_ELLIPTIC_RIM_CLOSEST,
            preserve_spline_elliptic_knot_rim=self.original_mode == PLANAR_SPLINE_ELLIPTIC_KNOT_RIM_CLOSEST,
            preserve_spline_elliptic_multi_rim=self.original_mode == PLANAR_SPLINE_ELLIPTIC_MULTI_RIM_CLOSEST,
            preserve_spline_elliptic_inside_rim=self.original_mode == PLANAR_SPLINE_ELLIPTIC_INSIDE_RIM_CLOSEST,
            preserve_spline_elliptic_endpoint_rim=self.original_mode == PLANAR_SPLINE_ELLIPTIC_ENDPOINT_RIM_CLOSEST,
            preserve_spline_elliptic_two_endpoint_rims=self.original_mode == PLANAR_SPLINE_ELLIPTIC_TWO_ENDPOINT_RIMS_CLOSEST,
            preserve_spline_elliptic_shared_endpoint_rim=self.original_mode == PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_CLOSEST,
            detect_spline_elliptic=self.original_mode is None,
            preserve_spline_convex=self.original_mode==PLANAR_SPLINE_CONVEX_CLOSEST,
            preserve_spline_region=self.original_mode==PLANAR_SPLINE_REGION_CLOSEST,
            preserve_spline_pierced=self.original_mode==PLANAR_SPLINE_PIERCED_CLOSEST,
            preserve_spline_round=self.original_mode if self.original_mode in PLANAR_SPLINE_ROUND_MODES else None,
            preserve_round_spline=self.original_mode if self.original_mode in ROUND_SPLINE_MODES else None,
            preserve_spline_cylinder_rim=self.original_mode if self.original_mode in SPLINE_CYLINDER_RIM_MODES else None,
            preserve_spline_cylinder_side=(self.original_mode if self.original_mode in SPLINE_CYLINDER_GENERATOR_MODES else None),
            preserve_cylinder_spatial_spline=self.original_mode == CYLINDER_SPATIAL_SPLINE_CLOSEST,
            preserve_weighted_spatial_spline=self.original_mode == CYLINDER_WEIGHTED_SPATIAL_SPLINE,
            preserve_weighted_spatial_clamp=self.original_mode == CYLINDER_WEIGHTED_SPATIAL_CLAMP,
            preserve_weighted_spatial_two_sides=self.original_mode == CYLINDER_WEIGHTED_SPATIAL_TWO_SIDES,
            preserve_weighted_spatial_side_rim=self.original_mode == CYLINDER_WEIGHTED_SPATIAL_SIDE_RIM,
            preserve_weighted_spatial_corner=self.original_mode == CYLINDER_WEIGHTED_SPATIAL_CORNER,
            preserve_weighted_extended_corner=(self.original_mode if self.original_mode
                                               in CYLINDER_WEIGHTED_EXTENDED_CORNER_MODES else None),
            preserve_weighted_spatial_side=self.original_mode == CYLINDER_WEIGHTED_SPATIAL_SIDE,
            preserve_weighted_spatial_two_rims=self.original_mode == CYLINDER_WEIGHTED_SPATIAL_TWO_RIMS,
            preserve_cylinder_spatial_clamp=self.original_mode == CYLINDER_SPATIAL_SPLINE_CLAMP,
            preserve_cylinder_spatial_two_rims=self.original_mode == CYLINDER_SPATIAL_SPLINE_TWO_RIMS,
            preserve_cylinder_spatial_side=self.original_mode == CYLINDER_SPATIAL_SPLINE_SIDE,
            preserve_cylinder_spatial_two_sides=self.original_mode == CYLINDER_SPATIAL_SPLINE_TWO_SIDES,
            preserve_cylinder_spatial_side_rim=self.original_mode == CYLINDER_SPATIAL_SPLINE_SIDE_RIM,
            preserve_cylinder_spatial_corner=self.original_mode == CYLINDER_SPATIAL_SPLINE_CORNER,
            preserve_cylinder_spatial_two_corners=self.original_mode == CYLINDER_SPATIAL_SPLINE_TWO_CORNERS,
            preserve_cylinder_spatial_corner_two_sides=self.original_mode == CYLINDER_SPATIAL_SPLINE_CORNER_TWO_SIDES,
            preserve_cylinder_spatial_corner_two_rims=self.original_mode == CYLINDER_SPATIAL_SPLINE_CORNER_TWO_RIMS,
            preserve_transverse_spline=(self.original_mode if self.original_mode in TRANSVERSE_SPLINE_CYLINDER_MODES else None),
            preserve_affine_spline=self.original_mode if self.original_mode in AFFINE_SPLINE_VECTOR_MODES else None,
            preserve_polygon=self.original_mode == PLANAR_POLYGON_CLOSEST,
            preserve_annulus=self.original_mode == PLANAR_ANNULUS_CLOSEST,
            preserve_segment_pierced=self.original_mode == PLANAR_SEGMENT_PIERCED_CLOSEST,
            preserve_eccentric_planar=self.original_mode if self.original_mode in ECCENTRIC_PLANAR_MODES else None)
        if reference is not None:
            link[PROJECTION_DIRECTION_REFERENCE] = dict(reference)
        if self.original_mode is not None and link['direction_mode'] != self.original_mode:
            raise ValueError('Relink must keep the original surface projection direction and mode.')
        if self.original_mode is not None and self.original_corner_roles != link.get('section_corner_roles'):
            raise ValueError('Relink must keep the original closest-point corner plateaus.')
        if (self.original_round_recipe is not None
                and self.original_round_recipe != (link.get('section_topology'), link.get('section_roles'),
                                                   link.get('section_ring'))):
            raise ValueError('Relink must keep the original round boundary roles and native pieces.')
        if (self.original_elliptic_spline is not None
                and self.original_elliptic_spline != link.get(ELLIPTIC_SPLINE_WITNESS)):
            raise ValueError('Relink must keep the original circular opening, directed sense and native spans.'
                             if self.original_mode == PLANAR_SPLINE_ELLIPTIC_INSIDE_RIM_CLOSEST else
                             'Relink must keep the original circular opening, endpoint and directed spans.'
                             if self.original_mode == PLANAR_SPLINE_ELLIPTIC_ENDPOINT_RIM_CLOSEST else
                             'Relink must keep both original circular end owners and directed spline spans.'
                             if self.original_mode == PLANAR_SPLINE_ELLIPTIC_TWO_ENDPOINT_RIMS_CLOSEST else
                             'Relink must keep the shared circular opening and both directed endpoint arcs.'
                             if self.original_mode == PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_CLOSEST else
                             'Relink must keep the original elliptical opening types and native spline spans.')
        if (self.original_polygon_topology is not None
                and self.original_polygon_topology != link.get('section_topology')):
            message = ('Relink must keep the original nearest conic curve types.'
                       if self.original_mode in (ECCENTRIC_CONIC_CLOSEST, PLANAR_CONIC_REGION_CLOSEST, PLANAR_CONIC_PIERCED_CLOSEST)
                       else 'Relink must keep the original nearest spline curve types.')
            if self.original_mode in (ECCENTRIC_SEGMENT_CLOSEST, PLANAR_SEGMENT_PIERCED_CLOSEST):
                message = 'Relink must keep the original nearest segment curve types.'
            raise ValueError(message)
        return link, geometry

    @staticmethod
    def _plate_section_row_end(link, branch):
        owners = link.get(PLATE_END_OWNERS, {})
        if branch == 1 and 'start' in owners:
            return 'start'
        if branch == 3 and 'end' in owners:
            return 'end'
        return None

    def _preview_faces(self, faces):
        manager = self.manager
        graph = manager.history_edit_graph
        if self.edit_context != (graph, manager.history_edit_id):
            self.clear_preview()
            self.status('The sketch changed. Reopen the projection tool.')
            return
        mode, vector = self.settings()
        intersection = self.sketch_pair or self.face_pair or mode in ('intersection', 'intersection_curtain', 'intersection_group', 'intersection_exact_spline')
        apply_label = 'Apply Intersection' if intersection else 'Apply Projection'
        active_sources = self._active_sources()
        direction = (self.fixed_direction_reference or (self.direction_reference() if self.direction_reference else None)
                     if mode == 'vector' else None)
        resolved = None
        if direction is not None:
            try:
                resolved = resolve_projection_direction(direction, graph.results, graph.body_names)
            except ValueError:
                pass  # The native pair builders report the unavailable reference.
        observed_targets = tuple(id(graph.results.get(self._face_feature(face)[0])) for face in faces)
        geometry_key = (id(graph.results.get(self.source_id)), observed_targets)
        key = (id(graph), active_sources, faces, mode, vector, direction, resolved, geometry_key, self.multiple_faces,
               self.face, tuple(self.faces), self.target_id, self.keep_projection_link,
               frozenset(self.excluded_pairs), self.closest_guides)
        if key == self.preview_key:
            return
        had_preview = bool(self.preview)
        explicit_batch = (not intersection and (self.multiple_sources or self.multiple_faces)
                          and bool(active_sources and faces) and (self.face is not None or bool(self.faces)))
        same_path = self.preview_key is not None and self.preview_key[:-1] == key[:-1]
        saved_rows = self.review_rows if same_path else ()
        selected = self.highlighted_section if same_path else None
        self.clear_preview(render=False, notify_review=not same_path, notify_pairs=not explicit_batch)
        self.preview_key = key
        if self.face_pair and self.source is not None:
            self.preview.extend(self._outline_source(self.source))
        if active_sources and faces:
            try:
                limit=8 if mode==GENERIC_APPROXIMATE_CURVE_CLOSEST else self.max_batch_projections
                if len(active_sources)*len(faces) > limit:
                    raise ValueError('Select at most 8 curve and face pairs for approximate closest projection.'
                                     if mode==GENERIC_APPROXIMATE_CURVE_CLOSEST else
                                     'Select at most 48 curve and face pairs for one projection.')
                pair_slots = [(source_index, face_index)
                              for source_index in range(len(active_sources))
                              for face_index in range(len(faces))]
                if explicit_batch:
                    self.pair_cache.begin((id(graph), mode, vector, direction, resolved))

                    def build(source, face):
                        target_id, index = self._face_feature(face)

                        def compute():
                            if self.multiple_sources:
                                return self._build_link(face, graph, mode, vector, source=source)
                            return self._build_link(face, graph, mode, vector)

                        return self.pair_cache.build((source, target_id, index),
                            graph.results.get(self.source_id), graph.results.get(target_id), compute)

                    pairs, findings = review_projection_pairs(active_sources, faces, build, self._face_feature,
                        limit=limit, excluded=self.excluded_pairs)
                    self._review_pairs(findings)
                    pair_slots = [slot for slot, result in zip(pair_slots, findings, strict=True) if result.included]
                    if not pairs:
                        failure = next((row for row in findings if row.included and not row.usable), None)
                        if failure is None:
                            self.status('Include at least one curve and face pair before applying.')
                        else:
                            self.manager.status_callback(self.translate(
                                'Projection pair {source}/{face} failed. Check the pair diagnostics.'
                            ).format(source=failure.source_number, face=failure.face_number))
                        if had_preview:
                            manager.plotter.render()
                        return
                elif self.multiple_sources:
                    pairs = [self._build_link(face, graph, mode, vector, source=source)
                             for source in active_sources for face in faces]
                else:
                    pairs = [self._build_link(face, graph, mode, vector) for face in faces]
                self.preview_links = tuple(link for link, _ in pairs)
                self.preview_geometry = tuple(geometry for _, geometry in pairs)
                self.preview_link = self.preview_links[0]
                groups = [link['section_topology'] for link, _ in pairs if link['direction_mode'] in SECTION_GROUP_MODES]
                rows, circular_results, ellipse_results = [], [], []
                rational_cone_results, cone_generator_results, point_results = [], [], []
                for (source_number, support), (link, geometry) in zip(pair_slots, pairs, strict=True):
                    source = active_sources[source_number]
                    support_choice = faces[support]
                    target_id, face_index = self._face_feature(support_choice)
                    target_label = self.target_catalog.get(target_id, '') if self.cross_feature_targets else ''
                    support += 1
                    if geometry.points:
                        coords = np.asarray([tuple(point) for point in geometry.points])
                        self.preview.append(manager.plotter.add_points(coords, color='#8c4ac0', point_size=11,
                                                                      pickable=False, reset_camera=False, render=False))
                        point_results.extend(geometry.points)
                        if self.closest_guides and len(geometry.points) == 1:
                            point, = geometry.points
                            for t in (0., 1.):
                                start = self.lines[source].position_at(t)
                                if (start-point).length > 1.e-6:
                                    self.preview.append(manager.draw_sketch_edge(cad.Edge.make_line(start, point),
                                                                                 '#85b6cf', 2, pickable=False))
                    topology = link.get('section_topology', ())
                    if self.closest_guides and PLANAR_SPLINE_BOUNDARY_WITNESS in link:
                        self._closest_path_guides(self.lines[source],geometry.edges)
                    if self.closest_guides and link['direction_mode'] in (*CYLINDER_SPATIAL_SPLINE_MIXED_MODES, *CENTRAL_SPLINE_SPHERE_MIXED_MODES, *ECCENTRIC_PLANAR_MODES,*PIECEWISE_ROUND_CLOSEST_MODES,*PLANAR_SPLINE_ROUND_MODES,*PLANAR_CONIC_ROUND_MODES,*ELLIPTIC_SPLINE_MODES,PLANAR_SPLINE_CONVEX_CLOSEST,PLANAR_SPLINE_REGION_CLOSEST,PLANAR_SPLINE_PIERCED_CLOSEST,PLANAR_SEGMENT_PIERCED_CLOSEST,PLANAR_CONIC_CONVEX_CLOSEST,PLANAR_CONIC_REGION_CLOSEST,PLANAR_CONIC_PIERCED_CLOSEST,PLANAR_RECTANGLE_CLOSEST, PLANAR_DISK_CLOSEST, *ELLIPTIC_CLOSEST_MODES, PLANAR_CONVEX_CLOSEST, PLANAR_POLYGON_CLOSEST, PLANAR_ANNULUS_CLOSEST):
                        self._closest_path_guides(self.lines[source], geometry.edges)
                    by_branch = {}
                    roles = link.get('section_roles', ())
                    if link['direction_mode'] in CENTRAL_SPLINE_SPHERE_RIM_MODES:
                        roles = ('upper-spherical-rim' if link['direction_mode'] in CENTRAL_SPLINE_SPHERE_UPPER_RIM_MODES
                                 else 'lower-spherical-rim',)
                    colors = (_planar_role_colors(roles) if link['direction_mode'] in (*CIRCULAR_BOUNDARY_ROLE_MODES, *ELLIPTIC_CLOSEST_MODES, *ELLIPTIC_SPLINE_RIM_MODES)
                              else {})
                    for piece_index, (name, edge) in enumerate(geometry.edges):
                        color = ('#a887e3' if link['direction_mode']==GENERIC_APPROXIMATE_CURVE_CLOSEST else
                                 '#d77a22' if self.keep_projection_link else '#3998c6')
                        if topology:
                            branch = int(name.split(':')[-2])
                            color = ('#d77a22', '#39b5ab', '#bc85de', '#90b557')[(branch - 1) % 4]
                        if colors:
                            color = colors.get(roles[piece_index], color)
                        actor = manager.draw_sketch_edge(edge, color, 5, pickable=False)
                        self.preview.append(actor)
                        if link['direction_mode'] in TILTED_ELLIPSE_CONE_SINGLE_SIDE_MODES:
                            cone_generator_results.append(edge)
                            if self.closest_guides:
                                self._closest_guides(self.lines[source], edge)
                        if link['direction_mode'] in (*TILTED_ELLIPSE_CONE_INTERIOR_MODES, TILTED_ELLIPSE_CONE_SECTOR_CLOSEST):
                            rational_cone_results.append(edge)
                            if self.closest_guides:
                                self._closest_guides(self.lines[source], edge)
                        if link['direction_mode'] in (*SPLINE_CYLINDER_GENERATOR_MODES, *CYLINDER_SPATIAL_SPLINE_INTERIOR_MODES) and self.closest_guides:
                            self._closest_guides(self.lines[source], edge, use_locus=True)
                        if link['direction_mode'] in (*TILTED_ELLIPSE_CONE_RIM_MODES, TILTED_ELLIPSE_CONE_SECTOR_START_RIM, TILTED_ELLIPSE_CONE_SECTOR_END_RIM, *ROUND_PATCH_PROJECTION_MODES, CENTRAL_CONIC_SPHERE_CLOSEST, *CENTRAL_SPLINE_SPHERE_SECTION_MODES, ELLIPTICAL_CYLINDER_CLOSEST, ECCENTRIC_CIRCLE_CYLINDER_CLOSEST, TILTED_ELLIPSE_CYLINDER_CLOSEST, TILTED_ELLIPSE_CYLINDER_SECTOR_CLOSEST, *TILTED_ELLIPSE_SINGLE_RIM_MODES, *CONIC_CYLINDER_COVERAGE_MODES, *SPHERE_CONIC_RIM_COVERAGE_MODES, *CONE_CONIC_RIM_MODES, *TORUS_CONIC_RIM_MODES, *TRANSVERSE_SPLINE_CYLINDER_MODES, *SPLINE_CYLINDER_RIM_MODES, *ROUND_SPLINE_MODES):
                            if link['direction_mode'] in (TILTED_ELLIPSE_CYLINDER_CLOSEST, TILTED_ELLIPSE_CYLINDER_SECTOR_CLOSEST):
                                ellipse_results.append(edge)
                            else:
                                circular_results.append(edge)
                            if self.closest_guides and link['direction_mode'] not in CENTRAL_SPLINE_SPHERE_MIXED_MODES:
                                coverage = link['direction_mode'] in (
                                    TILTED_ELLIPSE_CYLINDER_CLOSEST, TILTED_ELLIPSE_CYLINDER_SECTOR_CLOSEST, *TILTED_ELLIPSE_SINGLE_RIM_MODES, *CONIC_CYLINDER_COVERAGE_MODES, *SPHERE_CONIC_RIM_COVERAGE_MODES,
                                    *CONE_CONIC_RIM_MODES, *TORUS_CONIC_RIM_MODES, SPLINE_CYLINDER_COVERAGE, SPLINE_SECTOR_COVERAGE, *SPLINE_CYLINDER_RIM_MODES)
                                self._closest_guides(self.lines[source], edge, use_locus=coverage)
                        by_branch.setdefault(branch if topology else 1, []).append((actor, edge.length, edge.geom_type.name))
                    if (topology or self.cross_feature_targets) and (self.face is not None or self.faces):
                        certificates = topology or ({'closed': len(geometry.edges) == 1 and geometry.edges[0][1].is_closed},)
                        for branch, certificate in enumerate(certificates, 1):
                            group = by_branch.get(branch, ())
                            if not group:
                                continue
                            if self.cross_feature_targets:
                                key = f'{source_number+1}/{target_id}/{face_index}:{branch}'
                            else:
                                key = f'{source_number+1}/{support}:{branch}' if self.multiple_sources else f'{support}:{branch}'
                            details = ()
                            pinned_axial = CYLINDER_AXIAL_RIM_WITNESS in link
                            rims = tuple(rim for role in roles if (rim := axial_rim_role(role))) if pinned_axial else ()
                            if rims:
                                self.axial_rim_candidates[key] = (link, rims)
                            if (len(topology) == 1 and len(roles) == len(group)
                                    and link['direction_mode'] not in REVERSING_SKETCH_MODES):
                                details = tuple(
                                    SectionPreviewPiece(f'{key}/{i}', native,
                                        link.get('section_ring', role) if role == 'unclamped-azimuth' else role,
                                        length, link.get('section_ring', ''),
                                        ('start' if i == 1 else 'end' if i == len(group) else '')
                                        if link['direction_mode'] == PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_CLOSEST
                                        else '', axial_rim_role(role) if pinned_axial else None)
                                    for i, ((_, length, native), role) in enumerate(zip(group, roles, strict=True), 1)
                                )
                                self.section_piece_actors.update(
                                    (detail.key, (actor,)) for detail, (actor, _, _) in zip(details, group, strict=True))
                            self.axial_rim_candidates.update(
                                (detail.key, (link, (detail.axial_rim,))) for detail in details if detail.axial_rim)
                            plate_slot = self._plate_section_row_end(link,branch)
                            if plate_slot is not None:
                                self.plate_section_candidates[key] = (link,plate_slot,geometry.edges[branch-1][1])
                            if link['direction_mode'] in (*TWO_WINDOW_SECTION_MODES,*CONE_WINDOW_LINK_MODES):
                                self.two_window_candidates[key] = (link,branch,geometry.edges[branch-1][1])
                            spline_ends = ()
                            if SPLINE_SECTION_ENDPOINT_OWNERS in link:
                                spline_ends = spline_endpoint_descriptions(link,branch)
                                self.spline_endpoint_candidates[key] = (link,branch,geometry)
                            trim_ends = ()
                            round_ends = ()
                            if GENERIC_TRIM_ENDPOINTS in link:
                                trim_ends = tracked_trim_end_descriptions(link, branch)
                                round_ends = tracked_round_opening_descriptions(link, branch)
                                self.tracked_trim_candidates[key] = (link, branch, geometry)
                            if CLOSED_REVOLUTION_ANCHOR in link:
                                self.tracked_trim_candidates[key] = (link,branch,geometry)
                            rows.append(SectionPreviewRow(key, support, branch, certificate['closed'],
                                                          len(group), sum(length for _, length, _ in group),
                                                          certificate.get('nesting_depth'), details,
                                                          source_number+1 if self.multiple_sources else None,
                                                          target_label, face_index+1 if target_label else None,
                                                          f'reversing-sketch/{roles[branch-1]}'
                                                          if link['direction_mode'] in REVERSING_SKETCH_MODES
                                                          else f'sphere-pair/{roles[branch-1]}' if link['direction_mode'] == SPHERE_PAIR_SECTION
                                                          else f'sphere-patch-pair/{roles[branch-1]}' if link['direction_mode'] == SPHERICAL_PATCH_PAIR_SECTION
                                                          else f'cone-window/{roles[2*branch-2]}>{roles[2*branch-1]}'
                                                          if link['direction_mode'] in CONE_WINDOW_LINK_MODES
                                                          else f'cylinder-two-window/{roles[2*branch-2]}>{roles[2*branch-1]}'
                                                          if link['direction_mode'] in TWO_WINDOW_SECTION_MODES
                                                          else f'cylinder-sector-window/{roles[branch-1]}'
                                                          if link['direction_mode'] in (CYLINDER_SECTOR_OPENING_PLANE_SECTION,
                                                                                       PLATE_CLIPPED_SECTOR_SECTION)
                                                          else f'cylinder-window/{roles[branch-1]}'
                                                          if link['direction_mode'] == CYLINDER_OPENING_PLANE_SECTION
                                                          else f'revolution-plane:{branch}' if link['direction_mode'] == EXACT_REVOLUTION_PLANE_SECTION
                                                          else roles[branch-1] if link['direction_mode'] in
                                                          (CYLINDER_RAIL_SECTION, COAXIAL_ROUND_SECTION,
                                                           TRACKED_GENERIC_SPHERICAL_ARCS, SPHERICAL_SEAM_NORMALIZED_ARCS, TOROIDAL_ROUND_SECTION, *CROSS_CYLINDER_MODES, CONIC_RAIL_SECTION, OPEN_CONE_SECTION, *INCLINED_TORUS_MODES, SPHERE_PLANE_SECTION, SPHERE_PLANE_ARCS_SECTION, SPHERE_SECTOR_ARCS_SECTION, SPHERE_BAND_ARCS_SECTION, CYLINDER_PLANE_SECTION, CONE_PLANE_ELLIPSE_SECTION, TORUS_MERIDIAN_SECTION, TORUS_AXIAL_SECTION, TORUS_AXIAL_ARCS_SECTION, TORUS_MERIDIAN_ARCS_SECTION) else None,
                                                          tuple(map(tuple, link['section_corner_roles']))
                                                          if link['direction_mode'] in CYLINDER_CORNER_MODES
                                                          else (),
                                                          plate_slot,spline_ends,
                                                          link['direction_mode'] in ELLIPTIC_SPLINE_RIM_MODES, trim_ends, rims, round_ends,
                                                          link.get(GENERIC_TRIM_PLATE_ELLIPSE) is True,
                                                          tuple(item['operand'] for item in link[PHYSICAL_SEAM_JOINS][branch-1])
                                                          if link['direction_mode']==TRACKED_PHYSICAL_SEAM_SECTION else (),
                                                          link[CLOSED_REVOLUTION_ANCHOR]['operand']
                                                          if link['direction_mode']==TRACKED_CLOSED_REVOLUTION_SECTION else None,
                                                          link['direction_mode'] in INTERIOR_REFERENCE_MODES,
                                                          link['direction_mode']==TRACKED_PARTITIONED_INTERIOR_SECTION))
                            self.section_actors[key] = tuple(actor for actor, _, _ in group)
                self._review(rows)
                if selected is not None and tuple(rows) == saved_rows:
                    self.highlight_section(selected, render=False)
                if mode==GENERIC_APPROXIMATE_CURVE_CLOSEST:
                    reviews=tuple(geometry.approximation_review for _,geometry in pairs)
                    requested=max(item[0] for item in reviews)
                    measured=max(item[1] for item in reviews)
                    count=sum(item[2] for item in reviews)
                    prompt=('Approximate closest reference: measured {error:.6g} mm at {count} stations; tolerance {tolerance:.6g} mm. Click Apply Projection.'
                            if self.face is not None or self.faces else
                            'Approximate closest reference: measured {error:.6g} mm at {count} stations; tolerance {tolerance:.6g} mm. Select the face.')
                    from UI.model.sketch_generic_closest_runs import GENERIC_APPROXIMATE_TRIM_RUNS
                    message=self.translate(prompt).format(error=measured,count=count,tolerance=requested)
                    if any(run['role']=='vertex' for link,_ in pairs for run in link.get(GENERIC_APPROXIMATE_TRIM_RUNS,())):
                        message+=' '+self.translate('A stationary interval at an original corner creates no degenerate curve.')
                    if any(run.get('pieces')==2 for link,_ in pairs for run in link.get(GENERIC_APPROXIMATE_TRIM_RUNS,())):
                        message+=' '+self.translate('The original closed boundary is divided only at its parameter seam.')
                    self.manager.status_callback(message)
                elif not self.keep_projection_link and (self.face is not None or self.faces):
                    self.manager.status_callback(self.translate(
                        'Independent surface preview: {edges} curves, {points} points. Applying keeps exact copies without source links.'
                        if point_results else 'Independent surface preview: {count} curves. Applying keeps exact copies without source links.'
                    ).format(edges=sum(len(geometry.edges) for _, geometry in pairs), points=len(point_results),
                             count=sum(len(geometry.edges) for _, geometry in pairs)))
                elif groups:
                    pieces = sum(len(chain['types']) for group in groups for chain in group)
                    chains = sum(map(len, groups))
                    if len(pairs) == 1 and pairs[0][0]['direction_mode'] == CYLINDER_ARC_CLAMP_MODE:
                        prompt = ('Exact arc tied to its original cylinder boundaries. Click Apply Projection.'
                                  if self.face is not None or self.faces else
                                  'Exact arc tied to its original cylinder boundaries. Click the face to select it.')
                    elif len(pairs) == 1 and pairs[0][0]['direction_mode'] == EXACT_ALIGNED_PROJECTIVE_SKETCH_SECTION:
                        prompt = ('Exact intersection through a shared weighted spline knot: {chains} branches. Click Apply Intersection.'
                                  if self.face is not None else
                                  'Exact intersection through a shared weighted spline knot: {chains} branches. Click the second curve to select it.')
                    elif len(pairs) == 1 and pairs[0][0]['direction_mode'] == EXACT_PIECEWISE_PROJECTIVE_SKETCH_SECTION:
                        prompt = ('Exact intersection through knots of a weighted guide: {chains} branches. Click Apply Intersection.'
                                  if self.face is not None else
                                  'Exact intersection through knots of a weighted guide: {chains} branches. Click the second curve to select it.')
                    elif len(pairs) == 1 and pairs[0][0]['direction_mode'] == EXACT_MULTI_PROJECTIVE_SKETCH_SECTION:
                        prompt = ('Exact intersection through driver knots with a projective guide: {chains} branches. Click Apply Intersection.'
                                  if self.face is not None else
                                  'Exact intersection through driver knots with a projective guide: {chains} branches. Click the second curve to select it.')
                    elif len(pairs) == 1 and pairs[0][0]['direction_mode'] == EXACT_PROJECTIVE_REVERSING_SKETCH_SECTION:
                        prompt = ('Exact intersection with a projective spline guide: {chains} branches. Click Apply Intersection.'
                                  if self.face is not None else
                                  'Exact intersection with a projective spline guide: {chains} branches. Click the second curve to select it.')
                    elif len(pairs) == 1 and pairs[0][0]['direction_mode'] == PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_CLOSEST:
                        prompt = ('Both spline ends over one circular opening: {pieces} native edges. Click Apply Projection.'
                                  if self.face is not None or self.faces else
                                  'Both spline ends over one circular opening: {pieces} native edges. Click the face to select it.')
                    elif len(pairs) == 1 and pairs[0][0]['direction_mode'] == PLANAR_SPLINE_ELLIPTIC_TWO_ENDPOINT_RIMS_CLOSEST:
                        prompt = ('Spline ends over two separate circular openings: {pieces} native edges. Click Apply Projection.'
                                  if self.face is not None or self.faces else
                                  'Spline ends over two separate circular openings: {pieces} native edges. Click the face to select it.')
                    elif len(pairs) == 1 and pairs[0][0]['direction_mode'] == PLANAR_SPLINE_ELLIPTIC_ENDPOINT_RIM_CLOSEST:
                        start_over_rim = pairs[0][0][ELLIPTIC_SPLINE_WITNESS]['endpoint'] == 'start'
                        if self.face is not None or self.faces:
                            prompt = ('Spline starts over a circular opening: {pieces} native edges. Click Apply Projection.'
                                      if start_over_rim else
                                      'Spline ends over a circular opening: {pieces} native edges. Click Apply Projection.')
                        else:
                            prompt = ('One spline endpoint is over a circular opening: {pieces} native edges.'
                                      ' Click the face to select it.')
                    elif len(pairs) == 1 and pairs[0][0]['direction_mode'] == PLANAR_SPLINE_ELLIPTIC_INSIDE_RIM_CLOSEST:
                        prompt = ('Spline entirely over a circular opening: {pieces} native rim arcs. Click Apply Projection.'
                                  if self.face is not None or self.faces else
                                  'Spline entirely over a circular opening: {pieces} native rim arcs. Click the face to select it.')
                    elif len(pairs) == 1 and pairs[0][0]['direction_mode'] == PLANAR_SPLINE_ELLIPTIC_MULTI_RIM_CLOSEST:
                        prompt = ('Exact projection across several circular openings: {pieces} native edges. Click Apply Projection.'
                                  if self.face is not None or self.faces else
                                  'Exact projection across several circular openings: {pieces} native edges. Click the face to select it.')
                    elif len(pairs) == 1 and pairs[0][0]['direction_mode'] == PLANAR_SPLINE_ELLIPTIC_KNOT_RIM_CLOSEST:
                        prompt = ('One circular opening arc across a spline knot: {pieces} native edges. Click Apply Projection.'
                                  if self.face is not None or self.faces else
                                  'One circular opening arc across a spline knot: {pieces} native edges. Click the face to select it.')
                    elif len(pairs) == 1 and pairs[0][0]['direction_mode'] == PLANAR_SPLINE_ELLIPTIC_RIM_CLOSEST:
                        prompt = ('Exact spline projection with a circular opening arc: {pieces} native edges. Click Apply Projection.'
                                  if self.face is not None or self.faces else
                                  'Exact spline projection with a circular opening arc: {pieces} native edges. Click the face to select it.')
                    elif len(pairs) == 1 and pairs[0][0]['direction_mode'] == PLANAR_SPLINE_ELLIPTIC_CLOSEST:
                        prompt = ('Exact spline projection on an elliptical face: {pieces} native edges. Click Apply Projection.'
                                  if self.face is not None or self.faces else
                                  'Exact spline projection on an elliptical face: {pieces} native edges. Click the face to select it.')
                    elif any(link['direction_mode'] == EXACT_ROUND_SLOT_EXTRUDED_SECTION for link, _ in pairs):
                        prompt = ('Exact section along a round slot: {chains} curves. Click Apply Intersection.'
                                  if self.face is not None or self.faces else
                                  'Exact section along a round slot: {chains} curves. Click to select.')
                    elif any(link['direction_mode'] in (EXACT_COMPOSED_SKETCH_SECTION, EXACT_COMPOSED_EXTRUDED_SECTION,
                                                      EXACT_NATIVE_CHART_EXTRUDED_SECTION, EXACT_REDUCED_SKETCH_SECTION,
                                                      EXACT_REDUCED_EXTRUDED_SECTION)
                           for link, _ in pairs):
                        prompt = ('Exact synchronized section. Native edges: {pieces}. Click Apply Intersection.'
                                  if self.face is not None
                                  else 'Exact synchronized section. Native edges: {pieces}. Click to select.')
                    elif any(link['direction_mode']==TRACKED_PARTITIONED_INTERIOR_SECTION for link,_ in pairs):
                        prompt = ('Independent closed interior intersections: {chains} linked references without physical seams. Click Apply Intersection.'
                                  if self.face is not None or self.faces else
                                  'Independent closed interior intersections: {chains} linked references without physical seams. Click to select.')
                    elif any(link['direction_mode'] in INTERIOR_REFERENCE_MODES for link,_ in pairs):
                        prompt = ('Unique closed interior intersection: linked reference without a physical seam. Click Apply Intersection.'
                                  if self.face is not None or self.faces else
                                  'Unique closed interior intersection: linked reference without a physical seam. Click to select.')
                    elif intersection:
                        prompt = ('Intersection preview: {chains} curves, {pieces} native edges. Click Apply Intersection.'
                                  if self.face is not None or self.faces else
                                  'Intersection preview: {chains} curves, {pieces} native edges. Click to select.')
                    else:
                        prompt = ('Closest path preview: {chains} curves, {pieces} native edges. Click Apply Projection.'
                                  if self.face is not None or self.faces else
                                  'Closest path preview: {chains} curves, {pieces} native edges. Click to select.')
                    if any(link['direction_mode'] in WEIGHTED_SPLINE_SEAM_MODES for link, _ in pairs):
                        prompt = ('Exact weighted section on an internal spline seam: {chains} curves, {pieces} native edges. Click Apply Intersection.'
                                  if self.face is not None or self.faces else
                                  'Exact weighted section on an internal spline seam: {chains} curves, {pieces} native edges. Click to select.')
                    elif any(link['direction_mode'] == WEIGHTED_SPLINE_AXIS_SWITCH for link, _ in pairs):
                        prompt = ('Exact weighted section with a U/V switch: {chains} curves, {pieces} native edges. Click Apply Intersection.'
                                  if self.face is not None or self.faces else
                                  'Exact weighted section with a U/V switch: {chains} curves, {pieces} native edges. Click to select.')
                    elif any(link['direction_mode'] in MIXED_WEIGHT_SPLINE_MODES for link, _ in pairs):
                        prompt = ('Exact section of polynomial and weighted splines: {chains} curves, {pieces} native edges. Click Apply Intersection.'
                                  if self.face is not None or self.faces else
                                  'Exact section of polynomial and weighted splines: {chains} curves, {pieces} native edges. Click to select.')
                    elif any(link['direction_mode'] in DISTINCT_WEIGHT_SPLINE_MODES for link, _ in pairs):
                        prompt = ('Exact section with distinct spline weights: {chains} curves, {pieces} native edges. Click Apply Intersection.'
                                  if self.face is not None or self.faces else
                                  'Exact section with distinct spline weights: {chains} curves, {pieces} native edges. Click to select.')
                    elif len(pairs) == 1 and pairs[0][0]['direction_mode'] in CYLINDER_WEIGHTED_EXTENDED_CORNER_MODES:
                        prompt = ('Exact weighted rail and corner transitions: {pieces} native edges. Click Apply Projection.'
                                  if self.face is not None or self.faces else
                                  'Exact weighted rail and corner transitions: {pieces} native edges. Click the face to select it.')
                    elif len(pairs) == 1 and pairs[0][0]['direction_mode'] == CYLINDER_WEIGHTED_SPATIAL_CORNER:
                        prompt = ('Exact weighted rail at a cylinder corner: {pieces} native edges. Click Apply Projection.'
                                  if self.face is not None or self.faces else
                                  'Exact weighted rail at a cylinder corner: {pieces} native edges. Click the face to select it.')
                    elif len(pairs) == 1 and pairs[0][0]['direction_mode'] == CYLINDER_WEIGHTED_SPATIAL_SIDE_RIM:
                        prompt = ('Exact weighted rail, angular side and axial rim: {pieces} native edges. Click Apply Projection.'
                                  if self.face is not None or self.faces else
                                  'Exact weighted rail, angular side and axial rim: {pieces} native edges. Click the face to select it.')
                    elif len(pairs) == 1 and pairs[0][0]['direction_mode'] == CYLINDER_WEIGHTED_SPATIAL_TWO_SIDES:
                        prompt = ('Exact weighted rail and both angular sides: {pieces} native edges. Click Apply Projection.'
                                  if self.face is not None or self.faces else
                                  'Exact weighted rail and both angular sides: {pieces} native edges. Click the face to select it.')
                    elif len(pairs) == 1 and pairs[0][0]['direction_mode'] == CYLINDER_WEIGHTED_SPATIAL_SIDE:
                        prompt = ('Exact weighted rail and angular side: {pieces} native edges. Click Apply Projection.'
                                  if self.face is not None or self.faces else
                                  'Exact weighted rail and angular side: {pieces} native edges. Click the face to select it.')
                    elif len(pairs) == 1 and pairs[0][0]['direction_mode'] == CYLINDER_WEIGHTED_SPATIAL_TWO_RIMS:
                        prompt = ('Exact weighted rail and two axial rims: {pieces} native edges. Click Apply Projection.'
                                  if self.face is not None or self.faces else
                                  'Exact weighted rail and two axial rims: {pieces} native edges. Click the face to select it.')
                    elif len(pairs) == 1 and pairs[0][0]['direction_mode'] == CYLINDER_WEIGHTED_SPATIAL_CLAMP:
                        prompt = ('Exact weighted rail and axial rim: {pieces} native edges. Click Apply Projection.'
                                  if self.face is not None or self.faces else
                                  'Exact weighted rail and axial rim: {pieces} native edges. Click the face to select it.')
                    manager.status_callback(self.translate(prompt).format(chains=chains, pieces=pieces))
                elif self.excluded_pairs:
                    self.manager.status_callback(self.translate(
                        '{included} projection pairs ready. {excluded} pairs were excluded by you.'
                    ).format(included=len(pairs), excluded=sum(not row.included for row in self.pair_findings)))
                elif self.multiple_sources:
                    self.manager.status_callback(self.translate(
                        'Preview ready: {curves} source curves on {faces} target faces. Click Apply Projection.'
                    ).format(curves=len(active_sources),faces=len(faces)))
                elif point_results and len(point_results) == len(pairs):
                    prompt = ('Exact conical corner points: {count}. Click Apply Projection.'
                              if self.face is not None or self.faces else
                              'Exact conical corner points: {count}. Click the face to select it.')
                    manager.status_callback(self.translate(prompt).format(count=len(point_results)))
                elif cone_generator_results and len(cone_generator_results) == len(pairs):
                    unit = manager.document_units
                    length = sum(edge.length for edge in cone_generator_results) / LENGTH_UNITS[unit]
                    prompt = ('Exact generator on cone: {length:.6g} {unit}. Click Apply Projection.'
                              if self.face is not None or self.faces else
                              'Exact generator on cone: {length:.6g} {unit}. Click the face to select it.')
                    manager.status_callback(self.translate(prompt).format(length=length, unit=unit))
                elif rational_cone_results and len(rational_cone_results) == len(pairs):
                    unit = manager.document_units
                    length = sum(edge.length for edge in rational_cone_results) / LENGTH_UNITS[unit]
                    prompt = ('Exact rational curve on cone: {length:.6g} {unit}. Click Apply Projection.'
                              if self.face is not None or self.faces else
                              'Exact rational curve on cone: {length:.6g} {unit}. Click the face to select it.')
                    manager.status_callback(self.translate(prompt).format(length=length, unit=unit))
                elif ellipse_results and len(ellipse_results) == len(pairs):
                    unit = manager.document_units
                    length = sum(edge.length for edge in ellipse_results) / LENGTH_UNITS[unit]
                    prompt = ('Exact tilted ellipse on cylinder: {length:.6g} {unit}. Click Apply Projection.'
                              if self.face is not None or self.faces else
                              'Exact tilted ellipse on cylinder: {length:.6g} {unit}. Click the face to select it.')
                    manager.status_callback(self.translate(prompt).format(length=length, unit=unit))
                elif len(pairs) == 1 and pairs[0][0]['direction_mode'] == CYLINDER_WEIGHTED_SPATIAL_SPLINE:
                    prompt = ('Exact weighted spline on cylinder. Click Apply Projection.'
                              if self.face is not None or self.faces else
                              'Exact weighted spline on cylinder. Click the face to select it.')
                    manager.status_callback(self.translate(prompt))
                elif len(pairs) == 1 and pairs[0][0]['direction_mode'] == CYLINDER_SPATIAL_SPLINE_CLOSEST:
                    prompt = ('Exact spatial spline on the cylinder. Click Apply Projection.'
                              if self.face is not None or self.faces else
                              'Exact spatial spline on the cylinder. Click the face to select it.')
                    manager.status_callback(self.translate(prompt))
                elif len(pairs) == 1 and pairs[0][0]['direction_mode'] in SPLINE_CYLINDER_GENERATOR_MODES:
                    side = self.translate('start sector side' if pairs[0][0]['direction_mode'] == SPLINE_CYLINDER_GENERATOR_START
                                          else 'end sector side')
                    prompt = ('Exact cylindrical generator on the {side}. Click Apply Projection.'
                              if self.face is not None or self.faces else
                              'Exact cylindrical generator on the {side}. Click the face to select it.')
                    manager.status_callback(self.translate(prompt).format(side=side))
                elif len(pairs) == 1 and pairs[0][0]['direction_mode'] in SPLINE_CYLINDER_RIM_MODES:
                    unit = manager.document_units
                    length = circular_results[0].length / LENGTH_UNITS[unit]
                    mode = pairs[0][0]['direction_mode']
                    recipe = SPLINE_CYLINDER_SIDE_CLAMP_RECIPES.get(mode)
                    ordered = SPLINE_CYLINDER_BOTH_SIDES_RECIPES.get(mode)
                    clamped = recipe or ordered
                    rim = self.translate({
                        SPLINE_CYLINDER_UPPER_RIM:'upper cylinder rim',
                        SPLINE_CYLINDER_SECTOR_UPPER_RIM:'upper cylindrical sector rim',
                        SPLINE_CYLINDER_SECTOR_LOWER_RIM:'lower cylindrical sector rim',
                    }.get(mode,'lower cylinder rim') if clamped is None else
                        'upper cylindrical sector rim' if clamped[0]=='upper' else 'lower cylindrical sector rim')
                    prompt = ('Exact spline projection on the {rim}: {length:.6g} {unit}. Click Apply Projection.'
                              if self.face is not None or self.faces else
                              'Exact spline projection on the {rim}: {length:.6g} {unit}. Click the face to select it.')
                    note = ''
                    if recipe is not None:
                        owner = self.translate('first source endpoint' if recipe[2]=='first' else 'last source endpoint')
                        side = self.translate('start sector side' if recipe[1]=='start' else 'end sector side')
                        note = ' ' + self.translate('Clamped: {endpoint}, {side}.').format(endpoint=owner,side=side)
                    if ordered is not None:
                        low = self.translate('start sector side')
                        high = self.translate('end sector side')
                        first,last = (low,high) if ordered[1]=='start' else (high,low)
                        note = ' ' + self.translate('Both sides fixed: {first} → {last}.').format(first=first,last=last)
                    manager.status_callback(self.translate(prompt).format(rim=rim,length=length,unit=unit)+note)
                elif circular_results and len(circular_results) == len(pairs):
                    unit = manager.document_units
                    length = sum(edge.length for edge in circular_results) / LENGTH_UNITS[unit]
                    prompt = ('Exact circular projection: {length:.6g} {unit}. Click Apply Projection.'
                              if self.face is not None or self.faces else
                              'Exact circular projection: {length:.6g} {unit}. Click the face to select it.')
                    manager.status_callback(self.translate(prompt).format(length=length, unit=unit))
                elif self.multiple_faces and self.faces:
                    self.status('Click more faces to add them, or click a selected face to remove it.')
                else:
                    if self.sketch_pair:
                        self.status('Click the second sketch curve to select it.' if self.face is None
                                                else 'Spatial intersection preview ready. Click Apply Intersection.')
                    else:
                        self.status('Click the previewed face to select it.' if self.face is None
                                                else f'Preview is on the trimmed face. Click {apply_label}.')
            except (ValueError, RuntimeError) as exc:
                had_preview = had_preview or bool(self.preview)
                self.clear_preview(render=False)
                self.preview_key = key
                if self.face_pair and self.source is not None:
                    self.preview.extend(self._outline_source(self.source))
                self.status(str(exc))
        elif self.source is not None:
            self.status('Point to the second sketch curve (violet).' if self.sketch_pair
                        else 'Select the second support face (violet).' if self.face_pair
                        else 'Point to a supported face to preview the curve.')
        if self.preview or had_preview:
            manager.plotter.render()

    def set_closest_guides(self, enabled):
        self.closest_guides = bool(enabled)
        self.hover()

    def _closest_guides(self, source, result, *, use_locus=False):
        # A coverage arc's end is an extremal ray, not necessarily the source
        # endpoint's image. Use the native closest witness on the verified arc.
        for t in ((0.,) if source.is_closed else (0., 1.)):
            first = source.position_at(t)
            if use_locus:
                _, _, last = cad.Vertex(*first).distance_to_with_closest_points(result)
            else:
                last = result.position_at(t)
            if (first - last).length > 1.e-6:
                artist = self.manager.draw_sketch_edge(cad.Edge.make_line(first, last), '#85b6cf', 2,
                                                       pickable=False)
                self.preview.append(artist)

    def _closest_path_guides(self, source, named_edges):
        if not named_edges:
            return
        first, last = named_edges[0][1].position_at(0.), named_edges[-1][1].position_at(1.)
        for point, target in ((source.position_at(0.), first), (source.position_at(1.), last)):
            if (point - target).length > 1.e-6:
                self.preview.append(self.manager.draw_sketch_edge(cad.Edge.make_line(point, target), '#85b6cf', 2,
                                                                  pickable=False))

    def set_multiple_sources(self, enabled):
        if self.repair_id is not None or self.sketch_pair or self.face_pair:
            return
        if self.settings()[0] not in ('normal','vector','closest',GENERIC_APPROXIMATE_CURVE_CLOSEST):
            return
        enabled = bool(enabled)
        if self.multiple_sources == enabled:
            return
        self.multiple_sources = enabled
        self.selecting_sources = enabled
        self.sources = [self.source] if enabled and self.source is not None else []
        self.face = None
        self.faces.clear()
        self.excluded_pairs.clear()
        self._publish_targets()
        self.clear_preview()
        self.hover()

    def finish_source_selection(self):
        if not self.multiple_sources or not self.selecting_sources or not self.sources:
            if self.multiple_sources:
                self.status('Select at least one source curve before choosing target faces.')
            return False
        self.selecting_sources = False
        self.source = self.sources[0]
        self.clear_preview()
        self._refresh_vector_arrow()
        self.status('Now select target faces for the reviewed source curves.')
        return True

    def _hover_sources(self):
        target = self._picked_source()
        key = ('source batch',tuple(self.sources),target)
        if key == self.preview_key:
            return
        self.clear_preview(render=False)
        self.preview_key = key
        for token in self.sources:
            self.preview.append(self.manager.draw_sketch_edge(self.lines[token],'#49b8aa',4,pickable=False))
        if target is not None and target not in self.sources:
            self.preview.append(self.manager.draw_sketch_edge(self.lines[target],'#d77a22',4,pickable=False))
        self.manager.plotter.render()
        self.manager.status_callback(self.translate(
            'Selected source curves: {count}. Click curves to add or remove them, then choose target faces.'
        ).format(count=len(self.sources)))

    def hover(self):
        if self.edit_context != (self.manager.history_edit_graph, self.manager.history_edit_id):
            self.cancel_model_direction_pick()
            self.target_outline.clear(render=False)
            self.vector_arrow.clear(render=False)
            self.direction_witness.clear(render=False)
            self.clear_preview()
            return
        if self.direction_picker is not None:
            self.direction_picker.hover()
            return
        self._refresh_vector_arrow()
        if self.selecting_sources:
            self._hover_sources()
            return
        if self.source is None:
            key = self._picked_source()
            if key == self.preview_key:
                return
            had_preview = bool(self.preview)
            self.clear_preview(render=False)
            self.preview_key = key
            if key is not None:
                if self.face_pair:
                    self.preview.extend(self._outline_source(key))
                else:
                    self.preview.append(self.manager.draw_sketch_edge(self.lines[key], '#d77a22', 4, pickable=False))
            if had_preview or self.preview:
                self.manager.plotter.render()
        else:
            selected = tuple(self.faces) if self.multiple_faces else (() if self.face is None else (self.face,))
            face = self._picked_target() if self.cross_feature_targets or not selected else None
            choice = self._target_choice(face) if face is not None else None
            if self.cross_feature_targets:
                self._refresh_target_outlines(choice)
            self._preview_faces(selected or (() if choice is None else (choice,)))

    refresh_preview = hover

    def _plate_pair_pick_allowed(self,index,*,first,role_detector=plate_section_support_role):
        graph = self.manager.history_edit_graph

        def role(feature,face):
            return role_detector(face,named_solid=bool(graph.body_names.get(feature)))

        source = projection_support_faces(graph.results[self.source_id])
        target = projection_support_faces(graph.results[self.target_id])
        faces, picked = ((source,self.source_id) if first else (target,self.target_id))
        if not 0 <= index < len(faces):
            return False
        selected = role(picked,faces[index])
        if selected is None:
            return False
        counterpart = 'plate' if selected == 'sector' else 'sector'
        if first:
            return any(role(self.target_id,face) == counterpart for face in target)
        return self.source is not None and role(self.source_id,source[self.source]) == counterpart

    def _accept_exact_pair_pick(self, index, *, first):
        mode = self.settings()[0]
        if self.face_pair and mode in (PLATE_CLIPPED_SECTOR_SECTION, *TWO_WINDOW_SECTION_MODES, *CONE_WINDOW_LINK_MODES):
            def detector(face, *, named_solid):
                if mode == PLATE_CLIPPED_SECTOR_SECTION:
                    return plate_section_support_role(face,named_solid=named_solid)
                if mode in CONE_WINDOW_LINK_MODES:
                    return cone_window_support_role(face,named_solid=named_solid,mode=mode)
                if mode == TWO_WINDOW_PLATE_SECTION and not named_solid:
                    return None
                return two_window_section_support_role(face,named_solid=named_solid)

            if self._plate_pair_pick_allowed(index,first=first,role_detector=detector):
                if self.repair_face_kinds is None:
                    return True
                feature = self.source_id if first else self.target_id
                picked = projection_support_faces(self.manager.history_edit_graph.results[feature])[index]
                if picked.geom_type.name == self.repair_face_kinds[0 if first else 1]:
                    return True
            if not first:
                # A physically clicked replacement invalidates the displayed
                # candidate even when its native face kind is wrong.
                self.face = None
                self.clear_preview()
            self.status('Select the windowed conical side and a face of a separate solid plate.'
                        if mode in CONE_CLIPPED_WINDOW_MODES else
                        'Select the original windowed conical side and a bounded planar face.'
                        if mode in CONE_WINDOW_LINK_MODES else
                        'For plate clipping, select the windowed sector side and a straight-edged face of the solid plate.'
                        if mode == PLATE_CLIPPED_SECTOR_SECTION else
                        'Select the two-window cylinder side and a bounded planar face of a solid plate.'
                        if mode == TWO_WINDOW_PLATE_SECTION else
                        'Select the cylindrical side with two separate windows and a bounded planar face.')
            return False
        if self.repair_face_kinds is not None:
            expected = self.repair_face_kinds[0 if first else 1]
            if expected is not None:
                graph = self.manager.history_edit_graph
                shape = graph.results[self.source_id] if first else self.target_shape
                faces = projection_support_faces(shape)
                if not 0 <= index < len(faces) or faces[index].geom_type.name != expected:
                    self.status('Choose a face with the original native surface type.')
                    return False
        if self.face_pair and mode in SPLINE_SPLINE_SECTION_MODES:
            graph=self.manager.history_edit_graph
            faces=projection_support_faces(graph.results[self.source_id] if first else self.target_shape)
            if faces[index].geom_type.name not in ('BEZIER','BSPLINE'):
                self.status('Choose a native spline face for the exact pair.')
                return False
            return True
        if not self.face_pair or mode != 'intersection_exact_spline_pair':
            return True
        graph = self.manager.history_edit_graph
        source_faces = projection_support_faces(graph.results[self.source_id])
        target_faces = projection_support_faces(self.target_shape)
        if first:
            role = section_support_role(source_faces[index], self.original_mode)
            other = section_support_roles(target_faces, self.original_mode)
            accepted = roles_can_pair({role}, other)
        else:
            role = section_support_role(source_faces[self.source], self.original_mode)
            other = section_support_role(target_faces[index], self.original_mode)
            accepted = roles_can_pair({role}, {other})
        if not accepted:
            self.status('Exact face section needs one planar face and one compatible native spline face.')
        return accepted


    def apply(self):
        if self.edit_context != (self.manager.history_edit_graph, self.manager.history_edit_id):
            self.clear_preview()
            return False
        if self.direction_picker is not None:
            return self._apply_model_direction_pick()
        if self.selecting_sources:
            picked = self._picked_source()
            if picked is not None:
                if picked in self.sources:
                    self.sources.remove(picked)
                elif len(self.sources) < self.max_source_curves:
                    self.sources.append(picked)
                else:
                    self.status('Select at most 12 source curves per projection.')
                    return False
                self.source = self.sources[0] if self.sources else None
                self._prune_excluded_pairs()
                self._hover_sources()
            return False
        if self.source is None:
            picked = self._picked_source()
            if picked is not None and not self._accept_exact_pair_pick(picked, first=True):
                return False
            self.source = picked
            if self.source is not None:
                self.clear_preview()
                self._refresh_vector_arrow()
                self._face_pick_stage(True)
                if self.face_pair:
                    self.preview.extend(self._outline_source(self.source))
                    self.manager.plotter.render()
                self.status('Select a curve from the second sketch (violet).' if self.sketch_pair
                            else 'Select the second support face (violet).' if self.face_pair
                            else 'Now select a face on the target body.')
            return False
        if (face := self._picked_target()) is not None:
            if not self._accept_exact_pair_pick(face, first=False):
                return False
            choice = self._target_choice(face)
            if self.multiple_faces and choice in self.faces:
                self.faces.remove(choice)
            elif self.multiple_faces:
                if len(self.faces) >= self.max_target_faces:
                    self.status('Select at most 12 target faces per projection.')
                    return False
                self.faces.append(choice)
            else:
                self.face = face
            self._publish_targets()
            self._preview_faces(tuple(self.faces) if self.multiple_faces else (self.face,))
        return False

    def set_multiple_faces(self, enabled):
        if self.repair_id is not None or self.sketch_pair or self.face_pair:
            return
        enabled = bool(enabled)
        if enabled == self.multiple_faces:
            return
        self.multiple_faces = enabled
        self.excluded_pairs.clear()
        if enabled:
            self.faces = [] if self.face is None else [self._target_choice(self.face)]
            self.face = None
        else:
            self.face = next((index for feature, index in map(self._face_feature, self.faces)
                              if feature == self.target_id), None)
            self.faces.clear()
        self._publish_targets()
        self.hover()

    def reset_selection(self):
        self.cancel_model_direction_pick()
        self.pair_cache.reset()
        self.source, self.face = self.locked_section_index, None
        self.vector_arrow.clear(render=False)
        self.sources.clear()
        self.selecting_sources = self.multiple_sources
        self._face_pick_stage(self.locked_section_source is not None)
        self.faces.clear()
        self._publish_targets()
        self.clear_preview()
        self.status('Original spherical section face retained. Pick the replacement second face.'
                    if self.locked_section_source is not None
                    else 'Select a curve from the first sketch (blue).' if self.sketch_pair else self.source_hint)

    def confirm(self):
        if self.direction_picker is not None:
            self.status('Finish or cancel the model direction pick before applying.')
            return False
        if self.selecting_sources:
            self.finish_source_selection()
            return False
        faces = self._active_faces()
        if not faces or self.source is None:
            self.status('Select one curve in each sketch before applying.' if self.sketch_pair
                        else 'Select both support faces before applying.' if self.face_pair
                        else 'Select a source curve and a target face before applying.')
            return False
        if self.edit_context != (self.manager.history_edit_graph, self.manager.history_edit_id):
            self.status('The sketch changed. Reopen the projection tool.')
            return False
        self._preview_faces(faces)
        sources = self._active_sources()
        count = sum((key, *self._face_feature(face)) not in self.excluded_pairs for key in sources for face in faces)
        if not count or len(self.preview_links) != count:
            return False
        manager = self.manager
        graph, sketch_id = manager.history_edit_graph, manager.history_edit_id
        if self.repair_id is not None:
            from UI.model.sketch_lost_projections import relink_lost_projection

            try:
                if self.repair_context != (graph, sketch_id):
                    raise ValueError('The sketch changed. Reopen Manage Lost Projections.')
                mode, vector = self.settings()
                replacement, geometry = self._build_link(faces[0], graph, mode, vector)
                candidate = relink_lost_projection(graph, sketch_id, self.repair_id, replacement, geometry)
            except (ValueError, RuntimeError) as exc:
                self.status(str(exc))
                return False
            self._install(candidate, 'Spatial intersection relinked.' if self.sketch_pair or self.face_pair else 'Surface projection relinked.')
            return True
        params = deepcopy(next(feature.parameters for feature in graph.features if feature.id == sketch_id))
        links = params.setdefault('links', [])
        if any(same_surface_projection(link, proposed) for link in links for proposed in self.preview_links):
            self.status('These curves already have an intersection in this sketch.' if self.sketch_pair or self.face_pair
                        else 'This segment is already projected to that face in this direction.')
            return False
        links.extend(self.preview_links)
        try:
            if not self.keep_projection_link and sum(len(part.edges) for part in self.preview_geometry) > 256:
                raise ValueError('Keep at most 256 native edges in one independent projection.')
            candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
            candidate.edit(sketch_id, parameters=params)
            if (candidate.blocked.keys() - graph.blocked.keys()
                    or any(issues.keys() - graph.link_issues.get(key, {}).keys()
                           for key, issues in candidate.link_issues.items())):
                raise ValueError('Projection would leave a dependent feature or projected link unresolved.')
            if not self.keep_projection_link:
                from UI.model.sketch_lost_projections import detach_sketch_links

                # Author a checked provisional result, then freeze its exact
                # rebuilt 3D geometry. Never install the provisional links in
                # history: one Undo removes the whole independent projection.
                candidate = detach_sketch_links(candidate, sketch_id, tuple(link['id'] for link in self.preview_links))
        except (ValueError, RuntimeError) as exc:
            self.status(str(exc))
            return False
        self._install(candidate, 'Approximate closest reference added. Continue selecting or click Done.'
                      if any(link['direction_mode']==GENERIC_APPROXIMATE_CURVE_CLOSEST for link in self.preview_links) else
                      'Independent surface curves kept. Continue selecting or click Done.'
                      if not self.keep_projection_link else
                      'Spatial intersection added. Continue selecting or click Done.' if self.sketch_pair or self.face_pair
                      else 'Surface projection added. Continue selecting or click Done.')
        return True

    def _install(self, candidate, message):
        manager = self.manager
        self.pair_cache.reset()
        self.source = self.face = None
        self.vector_arrow.clear(render=False)
        self.sources.clear()
        self.selecting_sources = self.multiple_sources
        self._face_pick_stage(False)
        self.faces.clear()
        self._publish_targets()
        self.clear_preview(render=False)
        manager.record_sketch_constraint_change(candidate)
        manager.history_edit_graph = candidate
        self.edit_context = (candidate, manager.history_edit_id)
        manager.history_selection = None
        manager.render_history_sketch()
        self.status(message)
