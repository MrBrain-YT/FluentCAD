"""Read-only source and support restrictions from an archived projection."""
from dataclasses import dataclass
from functools import cached_property

from UI.model.exact_affine_sketch_section import EXACT_STATION_EXTRUDED_MODES
from UI.model.exact_cylinder_rail_section import CYLINDER_RAIL_SECTION
from UI.model.exact_coaxial_round_section import COAXIAL_ROUND_SECTION
from UI.model.exact_toroidal_round_section import TOROIDAL_ROUND_SECTION
from UI.model.exact_conic_rail_section import CONIC_RAIL_SECTION
from UI.model.exact_inclined_torus_section import INCLINED_TORUS_MODES
from UI.model.exact_torus_meridian_section import TORUS_MERIDIAN_ARCS_SECTION, TORUS_MERIDIAN_SECTION
from UI.model.exact_torus_axial_section import TORUS_AXIAL_ARCS_SECTION, TORUS_AXIAL_SECTION
from UI.model.exact_sphere_band_arcs import SPHERE_BAND_ARCS_SECTION
from UI.model.exact_sphere_sector_arcs import SPHERE_SECTOR_ARCS_SECTION
from UI.model.exact_sphere_plane_section import SPHERE_PLANE_ARCS_SECTION, SPHERE_PLANE_SECTION
from UI.model.exact_cylinder_opening_plane_section import (
    CYLINDER_OPENING_PLANE_SECTION, CYLINDER_SECTOR_OPENING_PLANE_SECTION,
)
from UI.model.plate_clipped_section_links import PLATE_CLIPPED_SECTOR_SECTION
from UI.model.cylinder_two_window_section_links import (
    TWO_WINDOW_PLATE_SECTION, TWO_WINDOW_SECTION_MODES, two_window_section_support_role,
)
from UI.model.cone_window_section_links import CONE_WINDOW_LINK_MODES, cone_window_support_role
from UI.model.exact_cylinder_plane_section import CYLINDER_PLANE_SECTION
from UI.model.exact_cone_plane_ellipse import CONE_PLANE_ELLIPSE_SECTION
from UI.model.exact_open_cone_section import OPEN_CONE_SECTION
from UI.model.exact_cross_cylinder_section import CROSS_CYLINDER_MODES
from UI.model.exact_spline_spline_section import SPLINE_SPLINE_SECTION_MODES
from UI.model.tracked_two_sketch_sections import TRACKED_TWO_SKETCH_SECTION
from UI.model.project_to_surface import (
    CURTAIN_GROUP_MODES, EXACT_SKETCH_PAIR_MODES, EXACT_SPLINE_FACE_PAIR_MODES, EXACT_SPLINE_SECTION_MODES, FACE_PAIR_MODES,
    INTERSECTION_MODES, SECTION_GROUP_MODES, SKETCH_PAIR_MODES,
)
from UI.model.sketch_projection_support import projection_support_faces
from UI.model.sketch_surface_projection_session import available_projection_curves


def _native_geometry(reference):
    return reference.get('local', reference)['geometry']


@dataclass(frozen=True)
class GroupSurfaceRepairPlan:
    archived: dict

    @cached_property
    def mode(self):
        return self.archived['direction_mode']

    @property
    def sketch_pair(self):
        return self.mode in SKETCH_PAIR_MODES

    @property
    def face_pair(self):
        return self.mode in FACE_PAIR_MODES

    @property
    def source_kind(self):
        return 'projection_face' if self.face_pair else 'sketch_curve'

    @property
    def target_kind(self):
        return 'sketch_curve' if self.sketch_pair else 'projection_face'

    @cached_property
    def face_kinds(self):
        if self.sketch_pair:
            return None, None
        if self.face_pair:
            return tuple(_native_geometry(self.archived[field]) for field in ('source_face', 'target_face'))
        return None, _native_geometry(self.archived['target_face'])

    @cached_property
    def settings(self):
        mode = self.mode
        if mode in SPLINE_SPLINE_SECTION_MODES:
            fixed = 'intersection_exact_spline_spline'
        elif mode in (CYLINDER_RAIL_SECTION, COAXIAL_ROUND_SECTION, TOROIDAL_ROUND_SECTION, *CROSS_CYLINDER_MODES, CONIC_RAIL_SECTION, OPEN_CONE_SECTION, *INCLINED_TORUS_MODES, SPHERE_PLANE_SECTION, SPHERE_PLANE_ARCS_SECTION, SPHERE_SECTOR_ARCS_SECTION, SPHERE_BAND_ARCS_SECTION, CYLINDER_PLANE_SECTION, CYLINDER_OPENING_PLANE_SECTION, CYLINDER_SECTOR_OPENING_PLANE_SECTION, PLATE_CLIPPED_SECTOR_SECTION, *TWO_WINDOW_SECTION_MODES, *CONE_WINDOW_LINK_MODES, CONE_PLANE_ELLIPSE_SECTION, TORUS_MERIDIAN_SECTION, TORUS_AXIAL_SECTION, TORUS_AXIAL_ARCS_SECTION, TORUS_MERIDIAN_ARCS_SECTION):
            fixed = mode
        elif mode in EXACT_STATION_EXTRUDED_MODES:
            fixed = 'intersection_exact_extruded_pair'
        elif mode in EXACT_SPLINE_FACE_PAIR_MODES:
            fixed = 'intersection_exact_spline_pair'
        elif mode in EXACT_SKETCH_PAIR_MODES:
            fixed = 'intersection_exact_affine_sketch'
        elif mode == TRACKED_TWO_SKETCH_SECTION:
            fixed = 'intersection_tracked_sketch'
        elif mode in EXACT_SPLINE_SECTION_MODES:
            fixed = 'intersection_exact_spline'
        elif mode in (*CURTAIN_GROUP_MODES, *FACE_PAIR_MODES, *SKETCH_PAIR_MODES) and mode in SECTION_GROUP_MODES:
            fixed = 'intersection_group'
        elif mode.startswith('closest'):
            fixed = 'closest'
        else:
            raise ValueError('That archived surface projection cannot be staged in a group.')
        return fixed, None

    @property
    def section(self):
        return self.mode in INTERSECTION_MODES

    def allowed(self, graph, step, *, target):
        result = graph.results[step.id]
        native_type = self.face_kinds[target]
        if native_type is not None:
            if self.mode == PLATE_CLIPPED_SECTOR_SECTION and native_type == 'PLANE' and not graph.body_names.get(step.id):
                return False
            if self.mode in CONE_WINDOW_LINK_MODES:
                named = bool(graph.body_names.get(step.id))
                expected = 'sector' if native_type == 'CONE' else 'plate'
                return any(cone_window_support_role(face,named_solid=named,mode=self.mode) == expected
                           for face in projection_support_faces(result))
            if self.mode in TWO_WINDOW_SECTION_MODES:
                named = bool(graph.body_names.get(step.id))
                if (native_type == 'CYLINDER' or self.mode == TWO_WINDOW_PLATE_SECTION) and not named:
                    return False
                expected = 'sector' if native_type == 'CYLINDER' else 'plate'
                return any(two_window_section_support_role(face,named_solid=named) == expected
                           for face in projection_support_faces(result))
            return any(face.geom_type.name == native_type for face in projection_support_faces(result))
        if self.sketch_pair and getattr(result, 'plane', None) is None:
            return False
        return bool(available_projection_curves(result, None if target else self.mode))

    def allows_pair(self, graph, source_id, target_id):
        if source_id == target_id:
            return False
        if not self.sketch_pair:
            return True
        first, second = (getattr(graph.results.get(key), 'plane', None) for key in (source_id, target_id))
        return first is not None and second is not None and first.z_dir.cross(second.z_dir).length >= .01
