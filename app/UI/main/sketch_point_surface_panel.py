"""Reviewed point-only Project to Surface, independent of the curve picker."""
from copy import deepcopy
from dataclasses import replace
from math import dist
from typing import Callable, NamedTuple

from PySide6 import QtCore, QtWidgets
import pyvista as pv

from UI.main.sketch_point_projection_direction import PointProjectionDirection, point_axis_choices, point_geometry_choices
from UI.main.sketch_point_surface_pick import NamedSketchPointPick, PointSurfaceFacePick
from UI.main.sketch_tool_settings import SketchModifierPanel
from UI.model.conical_surface_offset import conical_sector
from UI.model.cylindrical_surface_offset import cylindrical_rectangle
from UI.model.project_to_surface import (
    make_bezier_point_projection, make_conical_point_projection, make_cylindrical_point_projection, make_planar_datum_projection,
    make_conical_opening_point_projection, make_conical_two_opening_point_projection, make_cylindrical_opening_point_projection,
    make_planar_point_projection, make_rectangular_bezier_point_projection,
    make_rational_bezier_point_projection, make_rectangular_rational_bezier_point_projection,
    make_rational_bspline_point_projection, make_rectangular_rational_bspline_point_projection,
    make_opened_rational_bspline_point_projection, make_double_opened_rational_bspline_point_projection,
    make_multi_opened_rational_bspline_point_projection, make_opened_rectangular_rational_bspline_point_projection,
    make_multi_opened_rectangular_rational_bspline_point_projection,
    make_chamfered_rational_bspline_point_projection, make_chamfered_rational_bspline_ray_projection,
    make_opened_chamfered_bspline_point_projection, make_opened_chamfered_bspline_ray_projection,
    make_multi_opened_rectangular_rational_bspline_ray_projection,
    make_spherical_patch_point_projection, make_spherical_point_projection,
    make_spherical_polar_patch_point_projection, make_spherical_sector_point_projection,
    make_toroidal_point_projection,
    make_rational_bspline_ray_projection,make_rational_bezier_ray_projection,make_spherical_ray_projection,
    make_axial_ray_projection,make_conical_opening_ray_projection,make_conical_two_opening_ray_projection,
    make_cylindrical_opening_ray_projection,
    make_toroidal_ray_projection,
    same_surface_projection,
)
from UI.model.sketch_rational_ray_recipes import (
    CHAMFERED_BSPLINE_RAY_RECIPE, OPENED_CHAMFERED_BSPLINE_RAY_RECIPE, BEZIER_RAY_RECIPE,SPHERICAL_RAY_RECIPE,CYLINDRICAL_RAY_RECIPE,CYLINDRICAL_OPENING_RAY_RECIPE,
    MULTI_RECTANGULAR_BSPLINE_RAY_RECIPE,
    CONICAL_RAY_RECIPE,CONICAL_OPENING_RAY_RECIPE,CONICAL_TWO_OPENING_RAY_RECIPE,TOROIDAL_RAY_RECIPE,
    RATIONAL_SURFACE_RAY_AXIS_MODES,RATIONAL_SURFACE_RAY_MODES,RAY_RECIPE_BY_MODE,
)
from UI.model.sketch_conical_opening_point import conical_opening_support, conical_two_opening_support
from UI.model.sketch_cylindrical_opening_point import cylindrical_opening_support
from UI.model.sketch_round_vertex_projection import CURVED_VERTEX_CLOSEST_MODES, curved_vertex_link_family
from UI.model.sketch_bezier_point_projection import bezier_point_domain, rectangular_bezier_point_domain
from UI.model.sketch_rational_bspline_ray import RATIONAL_BSPLINE_RAY_OPENINGS
from UI.model.sketch_rational_bspline_point_projection import (
    rational_bspline_point_domain, rectangular_rational_bspline_point_domain, opened_rational_bspline_point_domain,
    double_opened_rational_bspline_point_domain, multi_opened_rational_bspline_point_domain,
    opened_rectangular_rational_bspline_point_domain, multi_opened_rectangular_rational_bspline_point_domain,
    MULTI_RECTANGULAR_BSPLINE_OPENINGS,
)
from UI.model.sketch_rational_bezier_point_projection import (
    rational_bezier_point_domain, rectangular_rational_bezier_point_domain,
)
from UI.model.sketch_chamfered_bspline_point_projection import (
    CHAMFERED_BSPLINE_POINT_TRIM, chamfered_rational_bspline_point_trim,
    OPENED_CHAMFERED_BSPLINE_TRIM, opened_chamfered_bspline_trim,
)
from UI.model.sketch_round_point_recipe import (
    CHAMFERED_RATIONAL_BSPLINE_POINT_RECIPE, OPENED_CHAMFERED_BSPLINE_POINT_RECIPE,
    BEZIER_POINT_RECIPE, CONICAL_POINT_RECIPE, CONICAL_OPENING_POINT_RECIPE, CONICAL_TWO_OPENING_POINT_RECIPE,
    CYLINDRICAL_POINT_RECIPE, CYLINDRICAL_OPENING_POINT_RECIPE,
    RECTANGULAR_BEZIER_POINT_RECIPE,
    ROUND_POINT_RECIPE_BY_MODE, ROUND_POINT_RECIPES, RATIONAL_BEZIER_POINT_RECIPE, RECTANGULAR_RATIONAL_BEZIER_POINT_RECIPE,
    RATIONAL_BSPLINE_POINT_RECIPE, RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE, OPENED_RATIONAL_BSPLINE_POINT_RECIPE,
    DOUBLE_OPENED_RATIONAL_BSPLINE_POINT_RECIPE, MULTI_OPENED_RATIONAL_BSPLINE_POINT_RECIPE,
    OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE, MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE,
    SPHERICAL_PATCH_POINT_RECIPE, SPHERICAL_POINT_RECIPE, SPHERICAL_POLAR_PATCH_POINT_RECIPE,
    SPHERICAL_SECTOR_POINT_RECIPE, TOROIDAL_POINT_RECIPE,
)
from UI.model.sketch_lost_projections import (
    check_lost_relink_pick, detach_sketch_links, is_reviewed_point_ray, lost_planar_projection_point,
    relink_lost_projection, reviewed_ray_support_replacement,
)
from UI.model.sketch_planar_point_projection import (
    DATUM_POINT_KIND, PLANAR_DATUM_POINT_CLOSEST, PLANAR_GEOMETRY_VECTOR_MODES,
    PLANAR_POINT_CLOSEST, PLANAR_POINT_MODES, PLANAR_POINT_VECTOR_MODES,
    named_planar_source_point, native_datum_source_point,
)
from UI.model.sketch_planar_elliptic_point import PLANAR_ELLIPTIC_POINT_REGION, planar_elliptic_point_region
from UI.model.sketch_planar_native_closest import PLANAR_NATIVE_CLOSEST_REGION
from UI.model.sketch_planar_native_ray import (
    PLANAR_NATIVE_RAY_REGION, has_native_planar_ray_trim, native_planar_ray_support_matches,
)
from UI.model.sketch_planar_round_point import PLANAR_ROUND_POINT_REGION, planar_round_point_kind
from UI.model.sketch_projection_support import projection_support_faces
from UI.model.sketch_projection_support_overlay import ProjectionSupportOverlay
from UI.model.sketch_projection_direction_picker import SketchProjectionDirectionPicker
from UI.model.sketch_spherical_patch_point import spherical_patch_point_domain
from UI.model.sketch_spherical_point_projection import spherical_point_domain
from UI.model.sketch_spherical_polar_patch_point import spherical_polar_patch_point_domain
from UI.model.sketch_spherical_sector_point import spherical_sector_point_domain
from UI.model.sketch_toroidal_point_projection import TOROIDAL_POINT_REGION, toroidal_point_region


DATUM_PICK_ITEM = '@construction-point'


class _RoundFaceOptions(NamedTuple):
    validate: Callable
    project: Callable
    face_label: str
    direction_error: str
    preview: str


_ROUND_FACE_OPTIONS = {
    CYLINDRICAL_POINT_RECIPE: _RoundFaceOptions(cylindrical_rectangle, make_cylindrical_point_projection, 'Cylindrical side {number}',
                 'Cylindrical point projection requires Closest Point. Vector modes need a planar face.',
                 'Closest point on cylinder: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    CYLINDRICAL_OPENING_POINT_RECIPE: _RoundFaceOptions(
        cylindrical_opening_support, make_cylindrical_opening_point_projection,
        'Cylindrical side with rectangular opening {number}',
        'Choose Closest Point or a supported ray direction for this cylindrical side.',
        'Closest point on cylinder with opening: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    CONICAL_POINT_RECIPE: _RoundFaceOptions(conical_sector, make_conical_point_projection, 'Conical side {number}',
             'Conical point projection requires Closest Point. Vector modes need a planar face.',
             'Closest point on cone: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    CONICAL_OPENING_POINT_RECIPE: _RoundFaceOptions(
        conical_opening_support, make_conical_opening_point_projection,
        'Conical side with rectangular opening {number}',
        'Choose Closest Point or a supported ray direction for this conical side.',
        'Closest point on cone with opening: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    CONICAL_TWO_OPENING_POINT_RECIPE: _RoundFaceOptions(
        conical_two_opening_support, make_conical_two_opening_point_projection,
        'Conical side with two rectangular openings {number}',
        'Choose Closest Point or a supported ray direction for this conical side.',
        'Closest point on cone with two openings: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    SPHERICAL_POINT_RECIPE: _RoundFaceOptions(spherical_point_domain, make_spherical_point_projection, 'Spherical face {number}',
               'Spherical point projection requires Closest Point. Vector modes need a planar face.',
               'Closest point on sphere: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    SPHERICAL_SECTOR_POINT_RECIPE: _RoundFaceOptions(
        spherical_sector_point_domain, make_spherical_sector_point_projection, 'Spherical sector face {number}',
        'Spherical point projection requires Closest Point. Vector modes need a planar face.',
        'Closest point on spherical sector: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    SPHERICAL_PATCH_POINT_RECIPE: _RoundFaceOptions(
        spherical_patch_point_domain, make_spherical_patch_point_projection, 'Spherical patch face {number}',
        'Spherical point projection requires Closest Point. Vector modes need a planar face.',
        'Closest point on four-sided spherical patch: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    SPHERICAL_POLAR_PATCH_POINT_RECIPE: _RoundFaceOptions(
        spherical_polar_patch_point_domain, make_spherical_polar_patch_point_projection,
        'Spherical patch with one pole {number}',
        'Spherical point projection requires Closest Point. Vector modes need a planar face.',
        'Closest point on polar spherical patch: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    TOROIDAL_POINT_RECIPE: _RoundFaceOptions(
        toroidal_point_region, make_toroidal_point_projection, 'Toroidal face {number}',
        'Toroidal point projection requires Closest Point. Vector modes need a planar face.',
        'Closest point on torus: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    BEZIER_POINT_RECIPE: _RoundFaceOptions(
        bezier_point_domain, make_bezier_point_projection, 'Bézier face {number}',
        'Bézier point projection requires Closest Point. Vector modes need a planar face.',
        'Closest point on Bézier face: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    RECTANGULAR_BEZIER_POINT_RECIPE: _RoundFaceOptions(
        rectangular_bezier_point_domain, make_rectangular_bezier_point_projection, 'Trimmed Bézier face {number}',
        'Bézier point projection requires Closest Point. Vector modes need a planar face.',
        'Closest point on trimmed Bézier face: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    RATIONAL_BEZIER_POINT_RECIPE: _RoundFaceOptions(
        rational_bezier_point_domain, make_rational_bezier_point_projection, 'Weighted Bézier face {number}',
        'Bézier point projection requires Closest Point. Vector modes need a planar face.',
        'Closest point on weighted Bézier face: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    RECTANGULAR_RATIONAL_BEZIER_POINT_RECIPE: _RoundFaceOptions(
        rectangular_rational_bezier_point_domain, make_rectangular_rational_bezier_point_projection,
        'Trimmed weighted Bézier face {number}',
        'Bézier point projection requires Closest Point. Vector modes need a planar face.',
        'Closest point on trimmed weighted Bézier face: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    RATIONAL_BSPLINE_POINT_RECIPE: _RoundFaceOptions(
        rational_bspline_point_domain, make_rational_bspline_point_projection, 'Complete weighted B-spline face {number}',
        'Weighted B-spline point projection requires Closest Point. Vector modes need a planar face.',
        'Closest point on weighted B-spline face: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE: _RoundFaceOptions(
        rectangular_rational_bspline_point_domain, make_rectangular_rational_bspline_point_projection,
        'Trimmed weighted B-spline face {number}',
        'Weighted B-spline point projection requires Closest Point. Vector modes need a planar face.',
        'Closest point on trimmed weighted B-spline face: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    OPENED_RATIONAL_BSPLINE_POINT_RECIPE: _RoundFaceOptions(
        opened_rational_bspline_point_domain, make_opened_rational_bspline_point_projection,
        'Weighted B-spline face with one opening {number}',
        'Weighted B-spline point projection requires Closest Point. Vector modes need a planar face.',
        'Closest point on weighted B-spline face with opening: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    DOUBLE_OPENED_RATIONAL_BSPLINE_POINT_RECIPE: _RoundFaceOptions(
        double_opened_rational_bspline_point_domain, make_double_opened_rational_bspline_point_projection,
        'Weighted B-spline face with two openings {number}',
        'Weighted B-spline point projection requires Closest Point. Vector modes need a planar face.',
        'Closest point on weighted B-spline face with two openings: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    MULTI_OPENED_RATIONAL_BSPLINE_POINT_RECIPE: _RoundFaceOptions(
        multi_opened_rational_bspline_point_domain, make_multi_opened_rational_bspline_point_projection,
        'Weighted B-spline face with three or four openings {number}',
        'Weighted B-spline point projection requires Closest Point. Vector modes need a planar face.',
        'Closest point on weighted B-spline face with multiple openings: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE: _RoundFaceOptions(
        opened_rectangular_rational_bspline_point_domain, make_opened_rectangular_rational_bspline_point_projection,
        'Trimmed weighted B-spline face with openings {number}',
        'Weighted B-spline point projection requires Closest Point. Vector modes need a planar face.',
        'Closest point on trimmed weighted B-spline face with openings: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE: _RoundFaceOptions(
        multi_opened_rectangular_rational_bspline_point_domain,
        make_multi_opened_rectangular_rational_bspline_point_projection,
        'Trimmed weighted B-spline face with four openings {number}',
        'Choose Closest Point, Along Vector, or a construction direction for this trimmed B-spline face.',
        'Closest point on trimmed weighted B-spline with multiple openings: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    CHAMFERED_RATIONAL_BSPLINE_POINT_RECIPE: _RoundFaceOptions(
        chamfered_rational_bspline_point_trim, make_chamfered_rational_bspline_point_projection,
        'Chamfered weighted B-spline face {number}',
        'Choose Closest Point or a forward direction for the chamfered B-spline face.',
        'Closest point on chamfered B-spline face: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    OPENED_CHAMFERED_BSPLINE_POINT_RECIPE: _RoundFaceOptions(
        opened_chamfered_bspline_trim, make_opened_chamfered_bspline_point_projection,
        'Chamfered weighted B-spline face with opening {number}',
        'Choose Closest Point or a forward direction for the chamfered B-spline face.',
        'Closest point on chamfered B-spline with opening: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
}
_ROUND_FACE_KINDS = tuple(dict.fromkeys(recipe.face_kind.name for recipe in _ROUND_FACE_OPTIONS))


# Keep the mode, its topology witness and the authoring path in the same row
# so the review and the lost-support picker cannot disagree on opening counts.
_OPENED_AXIAL_RAYS = {
    CYLINDRICAL_OPENING_RAY_RECIPE: (cylindrical_opening_support, make_cylindrical_opening_ray_projection,
                                    'Directed point on cylinder with opening: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    CONICAL_OPENING_RAY_RECIPE: (conical_opening_support, make_conical_opening_ray_projection,
                                 'Directed point on cone with opening: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    CONICAL_TWO_OPENING_RAY_RECIPE: (conical_two_opening_support, make_conical_two_opening_ray_projection,
                                     'Directed point on cone with two openings: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
}
_OPENED_AXIAL_AUTHOR = {validate: make for validate, make, _ in _OPENED_AXIAL_RAYS.values()}


def point_sources(graph, receiver, modes=PLANAR_POINT_MODES):
    sources = {}
    if graph is None:
        return sources
    kinds = set(modes)
    datum_enabled = PLANAR_DATUM_POINT_CLOSEST in kinds or any(recipe.datum_mode in kinds for recipe in ROUND_POINT_RECIPES)
    named_enabled = PLANAR_POINT_CLOSEST in kinds or any(recipe.named_mode in kinds for recipe in ROUND_POINT_RECIPES)
    for feature in graph.features:
        if feature.id == receiver:
            break
        sketch = graph.results.get(feature.id)
        if (datum_enabled and feature.kind == DATUM_POINT_KIND
                and native_datum_source_point(sketch) is not None):
            sources[feature.id] = (feature.name, (DATUM_PICK_ITEM,))
            continue
        state = getattr(sketch, 'constraint_status', None)
        if named_enabled and feature.kind == 'planar_sketch' and state is not None:
            names = tuple(name for name in state.points if named_planar_source_point(sketch, name) is not None)
            if names:
                sources[feature.id] = (feature.name, names)
    return sources


def _round_face_options(face, required_recipe=None, torus_region=None, allowed_recipes=None, *,
                        trimmed_spline_openings=None, chamfered_spline_trim=None):
    for recipe, options in _ROUND_FACE_OPTIONS.items():
        if (recipe.face_kind != face.geom_type or (required_recipe is not None and recipe != required_recipe)
                or (allowed_recipes is not None and recipe not in allowed_recipes)):
            continue
        try:
            domain = options.validate(face)
            if torus_region is not None and (recipe is not TOROIDAL_POINT_RECIPE or torus_region != domain):
                continue
            if (trimmed_spline_openings is not None
                    and (recipe is not MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE
                         or len(domain[2]) != trimmed_spline_openings)):
                continue
            if (chamfered_spline_trim is not None
                    and (recipe not in (CHAMFERED_RATIONAL_BSPLINE_POINT_RECIPE,OPENED_CHAMFERED_BSPLINE_POINT_RECIPE)
                         or domain != chamfered_spline_trim)):
                continue
        except (ValueError, RuntimeError):
            continue
        return options
    return None


def _supported_point_face(face, kinds, round_recipe, torus_region, allowed_recipes, trimmed_spline_openings,
                          chamfered_spline_trim):
    kind = face.geom_type.name
    return kind in kinds and (
        kind == 'PLANE' or _round_face_options(face,round_recipe,torus_region,allowed_recipes,
                                              trimmed_spline_openings=trimmed_spline_openings,
                                              chamfered_spline_trim=chamfered_spline_trim) is not None)


def point_projection_supports(graph, receiver, *, kinds=('PLANE', *_ROUND_FACE_KINDS),
                              match_planar_region=False, planar_region=None, elliptic_region=None,
                              round_recipe=None, torus_region=None, allowed_recipes=None, trimmed_spline_openings=None, chamfered_spline_trim=None):
    targets = {}
    if graph is None:
        return targets
    for feature in graph.features:
        if feature.id == receiver:
            break
        result = graph.results.get(feature.id)
        faces = tuple(i for i, face in enumerate(projection_support_faces(result))
                      if _supported_point_face(face,kinds,round_recipe,torus_region,allowed_recipes,
                                               trimmed_spline_openings,chamfered_spline_trim) and (
                          not match_planar_region or face.geom_type.name != 'PLANE'
                          or (planar_round_point_kind(face) == planar_region
                              and planar_elliptic_point_region(face) == elliptic_region)))
        if faces:
            targets[feature.id] = (feature.name, faces)
    return targets


from UI.model.sketch_generic_trimmed_closest import (
    GENERIC_NUMERICAL_POINT_MODES,GENERIC_NUMERICAL_POINT_REFERENCE_ONLY,numerical_closest_support_available,
)
from UI.model.project_to_surface import make_generic_numerical_point_projection


def numerical_point_projection_supports(graph,receiver):
    """Offer original solid or independently authored faces beyond certified families."""
    from UI.model.sketch_projection_support import is_independent_surface_support
    targets={}
    if graph is None:
        return targets
    for feature in graph.features:
        if feature.id==receiver:
            break
        result=graph.results.get(feature.id)
        if not is_independent_surface_support(result) and (
                not graph.body_names.get(feature.id) or not callable(getattr(result,'solids',None)) or not result.solids()):
            continue
        indices=tuple(i for i,face in enumerate(projection_support_faces(result))
                      if numerical_closest_support_available(face))
        if indices:
            targets[feature.id]=(feature.name,indices)
    return targets


def planar_supports(graph, receiver, *, match_planar_region=False, planar_region=None, elliptic_region=None):
    return point_projection_supports(graph, receiver, kinds=('PLANE',),
                                     match_planar_region=match_planar_region, planar_region=planar_region,
                                     elliptic_region=elliptic_region)


class PointSurfaceSession:
    allows_geometry_direction = True
    command = 'project_surface_point'
    source_locked = False
    target_locked = False
    empty_catalog_message = 'Choose an earlier source point and a supported planar or round face.'
    face_field = 'Support face'
    face_pick_prompt = 'Click a supported planar or round face of the highlighted target.'
    selection_prompt = 'Choose a source point and a supported planar or round face.'
    overlap_message = 'Several named points overlap here. Choose a name from the list.'

    def __init__(self, manager, translate, *, repair_id=None):
        self.manager = manager
        self.translate = translate
        self.edit_id = manager.history_edit_id
        self.installed = manager.history_edit_graph if self.edit_id is not None else manager.parametric_graph
        self.baseline = self.installed.to_data() if self.installed is not None else None
        self.repair_id = repair_id
        self.last_point = (lost_planar_projection_point(self.installed, self.edit_id, repair_id)
                           if repair_id is not None and self.edit_id is not None else None)
        if repair_id is not None and self.last_point is None:
            raise ValueError('The selected point projection is no longer available to relink.')
        self.original_mode = self.original_planar_region = self.original_elliptic_region = None
        self.original_torus_region = None
        self.original_trimmed_spline_openings = None
        self.original_chamfered_spline_trim = None
        self.original_native_closest = None
        self.original_ray = None
        if repair_id is not None:
            receiver = self.installed.feature_step(self.edit_id)
            original = next(link for link in receiver.parameters['links'] if link['id'] == repair_id)
            self.original_mode = original['direction_mode']
            self.original_planar_region = original.get(PLANAR_ROUND_POINT_REGION)
            self.original_elliptic_region = original.get(PLANAR_ELLIPTIC_POINT_REGION)
            self.original_native_closest = original.get(PLANAR_NATIVE_CLOSEST_REGION)
            self.original_torus_region = original.get(TOROIDAL_POINT_REGION)
            self.original_trimmed_spline_openings = original.get(MULTI_RECTANGULAR_BSPLINE_OPENINGS)
            self.original_chamfered_spline_trim = original.get(
                OPENED_CHAMFERED_BSPLINE_TRIM,original.get(CHAMFERED_BSPLINE_POINT_TRIM))
            if is_reviewed_point_ray(original):
                self.original_ray = original
                self.source_locked = True
                source_modes = (PLANAR_DATUM_POINT_CLOSEST if original['kind']==DATUM_POINT_KIND else PLANAR_POINT_CLOSEST,)
            else:
                source_modes = (self.original_mode,)
        else:
            source_modes = PLANAR_POINT_MODES
        self.sources = self.catalog_sources(self.installed, self.edit_id, source_modes)
        if getattr(self,'original_ray',None) is not None:
            key = self.original_ray['source_id']
            source = self.sources.get(key)
            name = self.original_ray.get('point_name',DATUM_PICK_ITEM)
            self.sources = {key:(source[0],(name,))} if source is not None and name in source[1] else {}
        self.exact_targets = self.catalog_targets(self.installed, self.edit_id)
        self.numerical_targets = numerical_point_projection_supports(self.installed,self.edit_id) if repair_id is None else {}
        self.numerical_mode=not self.exact_targets and bool(self.numerical_targets)
        self.targets=self.numerical_targets if self.numerical_mode else self.exact_targets
        if self.numerical_mode:
            self.face_pick_prompt='Click a bounded native face for the numerical closest point.'
            self.selection_prompt='Choose a source point and a bounded native face for the numerical closest point.'
        if not self.sources or not self.targets:
            raise ValueError(self.empty_catalog_message)
        self.graph, self.receiver = ((self.installed, self.edit_id) if self.edit_id is not None
                                     else manager.new_sketch_candidate(allow_empty=True))
        self.markers = []
        self.face_pick = PointSurfaceFacePick(manager)
        self.point_pick = NamedSketchPointPick(manager)
        self.direction_picker = None
        self.face_outline = ProjectionSupportOverlay(manager)
        self.preview_key = None
        self.review = None
        self.panel = None

    @staticmethod
    def catalog_sources(graph, receiver, modes):
        return point_sources(graph, receiver, modes)

    def _native_trim_targets(self, graph, receiver, region):
        compatible = {}
        for identifier, (name, indices) in planar_supports(graph, receiver).items():
            faces = projection_support_faces(graph.results.get(identifier))
            matches = tuple(index for index in indices if native_planar_ray_support_matches(faces[index], region))
            if matches:
                compatible[identifier] = name, matches
        return compatible

    def catalog_targets(self, graph, receiver):
        if self.original_mode is None:
            return point_projection_supports(graph, receiver)
        if getattr(self,'original_ray',None) is not None:
            if (record := self.original_ray.get(PLANAR_NATIVE_RAY_REGION)) is not None:
                return self._native_trim_targets(graph, receiver, record)
            recipe = RAY_RECIPE_BY_MODE[self.original_mode]
            kind = {'bspline':'BSPLINE','bezier':'BEZIER','spherical':'SPHERE','cylindrical':'CYLINDER',
                    'conical':'CONE','toroidal':'TORUS'}[recipe.family]
            targets = point_projection_supports(
                graph,receiver,kinds=(kind,),torus_region=self.original_torus_region,
                chamfered_spline_trim=self.original_chamfered_spline_trim)
            result = {}
            for identifier,(name,indices) in targets.items():
                faces = projection_support_faces(graph.results.get(identifier))
                selected = tuple(index for index in indices if self.ray_support_kind(faces[index],recipe))
                if selected:
                    result[identifier] = name,selected
            return result
        recipe = ROUND_POINT_RECIPE_BY_MODE.get(self.original_mode)
        if recipe is not None:
            return point_projection_supports(graph, receiver, kinds=(recipe.face_kind.name,), round_recipe=recipe,
                                             torus_region=self.original_torus_region,
                                             trimmed_spline_openings=self.original_trimmed_spline_openings,
                                             chamfered_spline_trim=self.original_chamfered_spline_trim)
        if self.original_native_closest is not None:
            return self._native_trim_targets(graph, receiver, self.original_native_closest)
        return planar_supports(graph, receiver, match_planar_region=True, planar_region=self.original_planar_region,
                               elliptic_region=self.original_elliptic_region)

    def ray_support_kind(self,face,recipe):
        options = _round_face_options(face,torus_region=self.original_torus_region)
        if options is None:
            return False
        validate = options.validate
        trimmed = recipe.is_trimmed(self.original_mode)
        if recipe.family=='bspline':
            if recipe is CHAMFERED_BSPLINE_RAY_RECIPE:
                return (validate is chamfered_rational_bspline_point_trim
                        and options.validate(face) == self.original_chamfered_spline_trim)
            if recipe is OPENED_CHAMFERED_BSPLINE_RAY_RECIPE:
                return (validate is opened_chamfered_bspline_trim
                        and options.validate(face) == self.original_chamfered_spline_trim)
            if validate in (chamfered_rational_bspline_point_trim,opened_chamfered_bspline_trim):
                return False
            count = self.original_ray[RATIONAL_BSPLINE_RAY_OPENINGS]
            if recipe is MULTI_RECTANGULAR_BSPLINE_RAY_RECIPE:
                return validate is multi_opened_rectangular_rational_bspline_point_domain and len(face.inner_wires()) == count
            if validate is multi_opened_rectangular_rational_bspline_point_domain:
                return False
            proper = validate in (rectangular_rational_bspline_point_domain,opened_rectangular_rational_bspline_point_domain)
            return proper == trimmed and len(face.inner_wires()) == count
        if recipe.family=='bezier':
            return validate is (rectangular_rational_bezier_point_domain if trimmed else rational_bezier_point_domain)
        if recipe.family=='spherical':
            return validate is (spherical_sector_point_domain if trimmed else spherical_point_domain)
        if recipe in _OPENED_AXIAL_RAYS:
            opening, _, _ = _OPENED_AXIAL_RAYS[recipe]
            return validate is opening and trimmed != opening(face)[3]
        if recipe.family in ('cylindrical','conical'):
            if validate is not (conical_sector if recipe.family == 'conical' else cylindrical_rectangle):
                return False
            domain = validate(face)
            return trimmed != domain[4 if recipe.family=='conical' else 2]
        return validate is toroidal_point_region

    def set_numerical_mode(self,enabled):
        enabled=bool(enabled)
        if enabled and (self.repair_id is not None or not self.numerical_targets):
            return False
        if self.numerical_mode==enabled:
            return False
        self.numerical_mode=enabled
        self.targets=self.numerical_targets if enabled else self.exact_targets
        self.face_pick_prompt=('Click a bounded native face for the numerical closest point.' if enabled
                               else type(self).face_pick_prompt)
        self.selection_prompt=('Choose a source point and a bounded native face for the numerical closest point.' if enabled
                              else type(self).selection_prompt)
        return True

    def label_face(self, target, index):
        face = projection_support_faces(self.graph.results.get(target))[index]
        if self.numerical_mode:
            return self.translate('Numerical support face {number}').format(number=index+1)
        options = _round_face_options(face, ROUND_POINT_RECIPE_BY_MODE.get(self.original_mode),
                                      self.original_torus_region,
                                      trimmed_spline_openings=self.original_trimmed_spline_openings,
                                             chamfered_spline_trim=self.original_chamfered_spline_trim)
        if options is not None:
            label = options.face_label
            if options.validate is multi_opened_rectangular_rational_bspline_point_domain and len(face.inner_wires()) == 3:
                label = 'Trimmed weighted B-spline face with three openings {number}'
        elif (region := planar_elliptic_point_region(face)) is not None:
            label = ('Elliptical face with openings {number}' if sum(region.values())
                     else 'Elliptical planar face {number}')
        else:
            label = {'disk': 'Circular planar face {number}', 'annulus': 'Planar ring face {number}'}.get(
                planar_round_point_kind(face), 'Trimmed planar face {number}' if has_native_planar_ray_trim(face)
                else 'Face {number}')
        return self.translate(label).format(number=index + 1)

    def title(self):
        return 'Relink Projected Point' if self.repair_id is not None else 'Point to Surface'

    def source_label(self):
        return ('Source sketch or construction point' if any(
            names == (DATUM_PICK_ITEM,) for _, names in self.sources.values()) else 'Source sketch')

    def point_label(self):
        return 'Named sketch point'

    def point_options(self, source):
        return tuple((name, self.translate('Construction point') if name == DATUM_PICK_ITEM else name)
                     for name in self.sources.get(source, ('', ()))[1])

    def current(self):
        manager = self.manager
        return (manager.sketch_editing and manager.history_edit_id == self.edit_id
                and (manager.history_edit_graph if self.edit_id is not None else manager.parametric_graph) is self.installed)

    def clipping_bounds(self):
        points = list(self.point_pick.positions.values())
        if self.markers and self.review is not None:
            points.extend(self.review[2:4])
            if self.last_point is not None:
                points.append(self.last_point)
        direction_picker=getattr(self,'direction_picker',None)
        for actor in (self.face_pick.actor,direction_picker.actor if direction_picker else None):
            if actor is not None:
                bounds=actor.GetBounds()
                points.extend((bounds[::2],bounds[1::2]))
        if not points:
            return None
        return tuple(v for axis in zip(*points, strict=True) for v in (min(axis), max(axis)))

    def _render_with_picks(self):
        self.manager.refresh_camera_clipping()
        self.manager.plotter.render()

    def clear_preview(self, render=True):
        if self.markers:
            for marker in self.markers:
                self.manager.highlight_renderer.RemoveActor(marker)
            self.markers.clear()
            if render and not getattr(self.manager.plotter, '_closed', False):
                self._render_with_picks()
        self.preview_key = None

    def _outline(self, hover=None):
        target = self.panel.target.currentData()
        index = self.panel.face.currentData()
        choice = (target, index) if target is not None and index is not None else None
        self.face_outline.refresh(self.graph, (choice,) if choice else (), target,
                                  focus=choice, hover=(target, hover) if hover is not None else None)

    def _pick_buttons(self):
        panel = self.panel
        panel.pick_face.setText(self.translate('Stop picking face' if self.face_pick.actor is not None
                                               else 'Pick Face in Viewport'))
        panel.pick_point.setText(self.translate('Stop picking point' if self.point_pick.source is not None
                                                else 'Pick Point in Viewport'))
        panel.pick_face.setEnabled(not self.target_locked and self.current() and panel.target.currentData() in self.targets)
        panel.pick_point.setEnabled(not self.source_locked and self.current()
                                    and bool(self.point_options(panel.source.currentData())))

    def start_direction_guide_pick(self,feature_id,kind):
        panel=self.panel
        if (panel is None or self.repair_id is not None or not self.current()
                or panel.direction is None or panel.direction.mode.currentData()!='guide'
                or kind not in ('model_edge','model_face')):
            return False
        selector=panel.direction.geometry_source
        if selector is None or selector.feature.currentData()!=feature_id or feature_id not in selector.choices:
            return False
        result=self.graph.results.get(feature_id)
        if result is None:
            return False
        self.cancel_direction_guide_pick()
        self.face_pick.close()
        self.point_pick.close()
        self.clear_preview(render=False)
        self.review=None
        panel.apply_button.setEnabled(False)
        try:
            self.direction_picker=SketchProjectionDirectionPicker(self.manager,feature_id,result,kind)
        except (ValueError,RuntimeError) as error:
            panel.set_message(self.translate(str(error)))
            return False
        selector.set_pick_active(True)
        self._pick_buttons()
        panel.set_message(self.translate('Pick a planar face for its normal.' if kind=='model_face'
                                         else 'Pick a straight edge for its direction.'))
        self._render_with_picks()
        return True

    def cancel_direction_guide_pick(self):
        if (picker:=getattr(self,'direction_picker',None)) is None:
            return False
        self.direction_picker=None
        picker.close()
        if self.panel is not None and self.panel.direction is not None:
            self.panel.direction.geometry_source.set_pick_active(False)
        return True

    def _accept_direction_pick(self):
        picker=self.direction_picker
        if not self.current() or self.graph.results.get(picker.feature_id) is not picker.shape:
            return self._invalid_pick()
        index=picker.picked()
        if index is None:
            return False
        selector=self.panel.direction.geometry_source
        self.cancel_direction_guide_pick()
        return selector.accept_model_pick(picker.feature_id,picker.kind,index)

    def toggle_point_pick(self):
        self.cancel_direction_guide_pick()
        panel = self.panel
        if panel is None or self.source_locked:
            return False
        if self.point_pick.source is not None:
            return self.refresh_preview()
        source = panel.source.currentData()
        if not self.current() or source not in self.sources:
            return False
        result = self.graph.results.get(source)
        positions = {}
        for name, _ in self.point_options(source):
            if (position := self.source_point(self.graph, source, name)) is not None:
                positions[name] = tuple(position)
        try:
            self.point_pick.begin(source, result, positions)
        except (ValueError, RuntimeError) as exc:
            panel.set_message(self.translate(str(exc)))
            return False
        self.face_pick.close()
        self.clear_preview(render=False)
        panel.apply_button.setEnabled(False)
        self._pick_buttons()
        self._outline()
        panel.set_message(self.translate('Click a highlighted point. Points are shown in front of other geometry.'))
        self._render_with_picks()
        return True

    def _point_candidates(self):
        source = self.panel.source.currentData()
        if self.current() and source == self.point_pick.source:
            return self.point_pick.candidates(self.graph.results.get(source))
        return ()

    def _point_prompt(self, names):
        message = (self.overlap_message if len(names) > 1
                   else 'Click the highlighted point to preview the projection.' if names
                   else 'Click a highlighted point. Points are shown in front of other geometry.')
        self.panel.set_message(self.translate(message))

    def _select_point(self):
        panel = self.panel
        if not self.current() or self.graph.results.get(self.point_pick.source) is not self.point_pick.result:
            return self._invalid_pick()
        names = self._point_candidates()
        if len(names) != 1:
            self._point_prompt(names)
            return False
        index = panel.point.findData(names[0])
        if index < 1:
            return self._invalid_pick()
        with QtCore.QSignalBlocker(panel.point):
            panel.point.setCurrentIndex(index)
        self.refresh_preview()
        return True

    def _invalid_pick(self):
        self.cancel_direction_guide_pick()
        self.face_pick.close()
        self.point_pick.close()
        self.face_outline.clear(render=False)
        self.clear_preview(render=False)
        self.review = None
        self._pick_buttons()
        self.panel.pick_face.setEnabled(False)
        self.panel.pick_point.setEnabled(False)
        self.panel.apply_button.setEnabled(False)
        self.panel.set_message(self.translate('The sketch changed. Reopen Point to Surface.'))
        self._render_with_picks()
        return False

    def toggle_face_pick(self):
        self.cancel_direction_guide_pick()
        panel = self.panel
        if panel is None or self.target_locked:
            return False
        if self.face_pick.actor is not None:
            self.face_pick.close()
            return self.refresh_preview()
        target = panel.target.currentData()
        if not self.current() or target not in self.targets:
            return False
        try:
            self.face_pick.begin(target, self.graph.results.get(target))
        except (ValueError, RuntimeError) as exc:
            panel.set_message(self.translate(str(exc)))
            return False
        self.point_pick.close()
        self.clear_preview(render=False)
        panel.apply_button.setEnabled(False)
        self._pick_buttons()
        panel.set_message(self.translate(self.face_pick_prompt))
        self._render_with_picks()
        return True

    def close(self):
        self.cancel_direction_guide_pick()
        self.face_pick.close()
        self.point_pick.close()
        self.face_outline.clear(render=False)
        self.clear_preview(render=False)
        self.review = None
        self.panel = None
        self._render_with_picks()

    def _picked_face(self):
        panel = self.panel
        if panel is None or not self.current():
            return None
        target = panel.target.currentData()
        if self.face_pick.target != target or target not in self.targets:
            return None
        return self.face_pick.face_at_pointer(self.graph.results.get(target))

    def hover(self):
        if self.panel is None:
            return
        if not self.current():
            self.refresh_preview()
        elif (picker:=getattr(self,'direction_picker',None)) is not None:
            picker.hover()
        elif self.point_pick.source is not None:
            names = self._point_candidates()
            if self.point_pick.shade(names):
                self._point_prompt(names)
                self.manager.plotter.render()
        elif self.face_pick.actor is not None:
            index = self._picked_face()
            target = self.face_pick.target
            self._outline(index if index in self.targets[target][1] else None)
        elif self.review is not None and not self.markers and not self.manager.control_modifier_active():
            self.refresh_preview()

    def apply(self):
        if self.panel is None:
            return False
        if getattr(self,'direction_picker',None) is not None:
            return self._accept_direction_pick()
        if self.point_pick.source is not None:
            return self._select_point()
        if self.face_pick.actor is None:
            return False
        target = self.face_pick.target
        if not self.current() or self.graph.results.get(target) is not self.face_pick.result:
            return self._invalid_pick()
        index = self._picked_face()
        if index not in self.targets[target][1]:
            self.panel.set_message(self.translate(self.face_pick_prompt))
            return False
        panel = self.panel
        self.face_pick.close()
        match = panel.face.findData(index)
        if match > 0:
            with QtCore.QSignalBlocker(panel.face):
                panel.face.setCurrentIndex(match)
            # Selecting a support only updates preview; Apply remains explicit.
            self.refresh_preview()
            return True
        self.refresh_preview()
        return False

    def source_point(self, graph, source, name):
        result = graph.results.get(source)
        if name != DATUM_PICK_ITEM:
            return named_planar_source_point(result, name)
        step = graph.feature_step(source)
        return native_datum_source_point(result) if step is not None and step.kind == DATUM_POINT_KIND else None

    def build(self, graph, choice, link_id=None):
        source, name, target, index = choice
        identifier = self.repair_id if link_id is None else link_id
        if getattr(self,'original_ray',None) is not None:
            return reviewed_ray_support_replacement(graph,self.receiver,identifier,target,index)
        support = graph.results.get(target), index, graph.body_names.get(target)
        faces = projection_support_faces(support[0])
        if not 0 <= index < len(faces):
            raise ValueError('The selected projection face is unavailable.')
        kind = faces[index].geom_type.name
        if self.numerical_mode:
            if self.repair_id is not None or self.panel is not None and not self.panel.keep_link.isChecked():
                raise ValueError(GENERIC_NUMERICAL_POINT_REFERENCE_ONLY)
            result=(self.source_point(graph,source,name) if name==DATUM_PICK_ITEM else graph.results.get(source))
            return make_generic_numerical_point_projection(source,result,target,*support,
                point_name=None if name==DATUM_PICK_ITEM else name,link_id=identifier)
        original_recipe = ROUND_POINT_RECIPE_BY_MODE.get(self.original_mode)
        if self.original_mode is not None and kind != (original_recipe.face_kind.name if original_recipe else 'PLANE'):
            raise ValueError('Relink must keep the original surface projection direction and mode.')
        options = _round_face_options(faces[index],original_recipe,self.original_torus_region,
                                      trimmed_spline_openings=self.original_trimmed_spline_openings,
                                             chamfered_spline_trim=self.original_chamfered_spline_trim)
        if options is None and self.original_chamfered_spline_trim is not None:
            if original_recipe is OPENED_CHAMFERED_BSPLINE_POINT_RECIPE:
                raise ValueError('Keep the original outer chamfer and rectangular opening of the weighted B-spline face.')
            raise ValueError('Relink must retain the original outer chamfer of the weighted B-spline face.')
        if options is None and self.original_trimmed_spline_openings is not None:
            raise ValueError('Keep the original opening count of the trimmed weighted B-spline face.')
        if kind != 'PLANE' and options is None:
            raise ValueError('The selected face does not match the reviewed round point projection.')
        if options is not None:
            result = (self.source_point(graph, source, name) if name == DATUM_PICK_ITEM
                      else graph.results.get(source))
            point_name = None if name == DATUM_PICK_ITEM else name
            direction = self.panel.direction if self.panel is not None else None
            mode = direction.mode.currentData() if direction is not None else 'closest'
            if mode in ('vector','axis','guide') and options.validate is opened_chamfered_bspline_trim:
                return make_opened_chamfered_bspline_ray_projection(
                    source,result,target,*support,vector=direction.input_for(graph),
                    point_name=point_name,link_id=identifier)
            if mode in ('vector','axis','guide') and options.validate is chamfered_rational_bspline_point_trim:
                return make_chamfered_rational_bspline_ray_projection(
                    source,result,target,*support,vector=direction.input_for(graph),
                    point_name=point_name,link_id=identifier)
            if mode in ('vector','axis','guide') and options.validate is multi_opened_rectangular_rational_bspline_point_domain:
                return make_multi_opened_rectangular_rational_bspline_ray_projection(
                    source,result,target,*support,vector=direction.input_for(graph),
                    point_name=point_name,link_id=identifier)
            if mode in ('vector','axis','guide') and options.validate is toroidal_point_region:
                return make_toroidal_ray_projection(
                    source,result,target,*support,vector=direction.input_for(graph),
                    point_name=point_name,link_id=identifier)
            if mode in ('vector','axis','guide') and (make_opening_ray := _OPENED_AXIAL_AUTHOR.get(options.validate)):
                return make_opening_ray(source,result,target,*support,vector=direction.input_for(graph),
                                        sector=not options.validate(faces[index])[3],
                                        point_name=point_name,link_id=identifier)
            if mode in ('vector','axis','guide') and options.validate in (cylindrical_rectangle,conical_sector):
                conical = options.validate is conical_sector
                domain = options.validate(faces[index])
                return make_axial_ray_projection(
                    source,result,target,*support,vector=direction.input_for(graph),
                    conical=conical,sector=not domain[4 if conical else 2],point_name=point_name,link_id=identifier)
            if mode in ('vector','axis','guide') and options.validate in (spherical_point_domain,spherical_sector_point_domain):
                return make_spherical_ray_projection(
                    source,result,target,*support,vector=direction.input_for(graph),
                    sector=options.validate is spherical_sector_point_domain,point_name=point_name,link_id=identifier)
            weighted_bezier = options.validate in (rational_bezier_point_domain,rectangular_rational_bezier_point_domain)
            if mode in ('vector','axis','guide') and (kind == 'BSPLINE' or weighted_bezier):
                trimmed = options.validate in (rectangular_rational_bspline_point_domain,
                                                opened_rectangular_rational_bspline_point_domain,
                                                rectangular_rational_bezier_point_domain)
                make_ray = make_rational_bezier_ray_projection if weighted_bezier else make_rational_bspline_ray_projection
                return make_ray(source,result,target,*support,vector=direction.input_for(graph),subtrim=trimmed,
                                point_name=point_name,link_id=identifier)
            if mode != 'closest':
                raise ValueError(options.direction_error)
            return options.project(source, result, target, *support, link_id=identifier, point_name=point_name)
        vector = self.panel.vector(graph) if self.panel is not None else None
        if name == DATUM_PICK_ITEM:
            point = self.source_point(graph, source, name)
            return make_planar_datum_projection(source, point, target, *support, link_id=identifier, vector=vector)
        return make_planar_point_projection(source, graph.results.get(source), name, target, *support,
                                            link_id=identifier, vector=vector)

    def refresh_preview(self):
        self.cancel_direction_guide_pick()
        panel = self.panel
        if panel is None:
            return False
        self.face_pick.close()
        self.point_pick.close()
        self._pick_buttons()
        self.clear_preview(render=False)
        self.review = None
        panel.apply_button.setEnabled(False)
        choice = panel.choice()
        message = self.selection_prompt
        if not self.current():
            self.face_outline.clear(render=False)
            message = 'The sketch changed. Reopen Point to Surface.'
        elif all(value is not None for value in choice):
            try:
                link, geometry = self.build(self.graph, choice)
                if self.repair_id is not None:
                    check_lost_relink_pick(self.graph, self.receiver, self.repair_id, link, geometry)
                origin = self.source_point(self.graph, choice[0], choice[1])
                origin, point = tuple(origin), tuple(geometry.points[0])
                self.review = choice, link, origin, point
                self.preview_key = choice
                if dist(origin, point) > 1.e-7:
                    self.markers.append(self.manager._highlight_geometry(pv.Line(origin, point), '#f2ce65', width=2.))
                for position, color, size in ((origin, '#f2ce65', 11.), (point, '#55dbcc', 14.)):
                    self.markers.append(self.manager._highlight_geometry(pv.PolyData([tuple(position)]), color, size=size))
                if self.last_point is not None and dist(self.last_point, point) > 1.e-8:
                    self.markers.append(self.manager._highlight_geometry(
                        pv.PolyData([self.last_point]), '#e88365', size=13.))
                panel.apply_button.setEnabled(True)
                if link['direction_mode'] in GENERIC_NUMERICAL_POINT_MODES:
                    role,distance=geometry.numerical_point_review
                    label={'surface':'face interior','edge':'original trim edge','vertex':'original trim vertex'}[role]
                    template='Numerical closest point ({role}): X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm; distance {distance:.6g} mm.'
                elif self.last_point is not None:
                    template = 'Replacement point: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'
                elif link['direction_mode'] in OPENED_CHAMFERED_BSPLINE_RAY_RECIPE.modes:
                    template = ('Point along construction direction on chamfered B-spline with opening: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'
                                if OPENED_CHAMFERED_BSPLINE_RAY_RECIPE.is_axis(link['direction_mode']) else
                                'Directed point on chamfered B-spline with opening: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.')
                elif link['direction_mode'] in CHAMFERED_BSPLINE_RAY_RECIPE.modes:
                    template = ('Point along construction direction on chamfered B-spline: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'
                                if CHAMFERED_BSPLINE_RAY_RECIPE.is_axis(link['direction_mode']) else
                                'Directed point on chamfered B-spline: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.')
                elif link['direction_mode'] in MULTI_RECTANGULAR_BSPLINE_RAY_RECIPE.modes:
                    template = ('Point along construction direction on trimmed B-spline: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'
                                if MULTI_RECTANGULAR_BSPLINE_RAY_RECIPE.is_axis(link['direction_mode']) else
                                'Point along vector on trimmed B-spline: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.')
                elif (opening := _OPENED_AXIAL_RAYS.get(RAY_RECIPE_BY_MODE.get(link['direction_mode']))) is not None:
                    template = opening[2]
                elif link['direction_mode'] in RATIONAL_SURFACE_RAY_AXIS_MODES:
                    if link['direction_mode'] in TOROIDAL_RAY_RECIPE.modes:
                        template = 'Point along construction direction on torus: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'
                    elif link['direction_mode'] in (*CYLINDRICAL_RAY_RECIPE.modes,*CONICAL_RAY_RECIPE.modes):
                        template = 'Point along construction direction on an axial face: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'
                    elif link['direction_mode'] in SPHERICAL_RAY_RECIPE.modes:
                        template = 'Point along construction direction on sphere: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'
                    elif link['direction_mode'] in BEZIER_RAY_RECIPE.modes:
                        template = 'Point along construction direction on Bézier: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'
                    else:
                        template = 'Point along construction direction on B-spline: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'
                elif PLANAR_NATIVE_RAY_REGION in link:
                    template = 'Directed point on trimmed planar face: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'
                elif PLANAR_NATIVE_CLOSEST_REGION in link:
                    template = 'Closest point on trimmed planar face: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'
                elif link['direction_mode'] in PLANAR_GEOMETRY_VECTOR_MODES:
                    template = 'Point along model geometry: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'
                elif link['direction_mode'] in (*PLANAR_POINT_VECTOR_MODES, *RATIONAL_SURFACE_RAY_MODES):
                    template = 'Point along vector: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'
                elif link['direction_mode'] in CURVED_VERTEX_CLOSEST_MODES:
                    template = _ROUND_FACE_OPTIONS[curved_vertex_link_family(link).recipe].preview
                elif recipe := ROUND_POINT_RECIPE_BY_MODE.get(link['direction_mode']):
                    template = _ROUND_FACE_OPTIONS[recipe].preview
                elif PLANAR_ELLIPTIC_POINT_REGION in link:
                    template = 'Closest point on ellipse: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'
                elif (region := link.get(PLANAR_ROUND_POINT_REGION)) is not None:
                    template = ('Closest point on disk: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.' if region == 'disk'
                                else 'Closest point on ring: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.')
                else:
                    template = 'Closest point: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'
                coordinates=dict(zip('xyz',point,strict=True))
                if link['direction_mode'] in GENERIC_NUMERICAL_POINT_MODES:
                    coordinates.update(role=self.translate(label),distance=distance)
                message=self.translate(template).format(**coordinates)
            except (ValueError, RuntimeError) as exc:
                message = str(exc)
        if self.current():
            self._outline()
        panel.set_message(self.translate(message))
        self._render_with_picks()
        return self.review is not None

    def confirm(self):
        panel = self.panel
        if panel is None or self.review is None or not panel.apply_button.isEnabled():
            return False
        manager = self.manager
        choice, original, source, point = self.review
        if not self.current() or panel.choice() != choice or self.installed.to_data() != self.baseline:
            self.face_outline.clear(render=False)
            self.clear_preview()
            self.review = None
            panel.apply_button.setEnabled(False)
            panel.set_message(self.translate('The sketch changed. Reopen Point to Surface.'))
            return False
        try:
            if self.edit_id is None:
                from UI.model.feature_graph import FeatureGraph

                base = FeatureGraph.from_data(self.graph.to_data(), previous=self.graph)
            else:
                base = manager.merged_history_graph()
            link, geometry = self.build(base, choice, original['id'])
            new_source = self.source_point(base, choice[0], choice[1])
            if not same_surface_projection(link, original) or dist(point, geometry.points[0]) > 1.e-8 or dist(source, new_source) > 1.e-8:
                raise ValueError('The point, face or direction changed after the preview.')
            if self.repair_id is not None:
                if lost_planar_projection_point(base, self.receiver, self.repair_id) != self.last_point:
                    raise ValueError('The saved projection point changed after the preview.')
                candidate = relink_lost_projection(base, self.receiver, self.repair_id, link, geometry)
            else:
                parameters = deepcopy(base.feature_step(self.receiver).parameters)
                links = parameters.setdefault('links', [])
                if any(same_surface_projection(existing, link) for existing in links):
                    raise ValueError('This point is already projected onto that face.')
                links.append(link)
                candidate = base.replacing(replace(base.feature_step(self.receiver), parameters=parameters))
                if (candidate.blocked.keys() - base.blocked.keys()
                        or any(issues.keys() - base.link_issues.get(key, {}).keys()
                               for key, issues in candidate.link_issues.items())):
                    raise ValueError('Projection would leave a dependent feature or projected link unresolved.')
                if not panel.keep_link.isChecked():
                    candidate = detach_sketch_links(candidate, self.receiver, (link['id'],))
        except (ValueError, RuntimeError) as exc:
            self.clear_preview()
            self.review = None
            panel.apply_button.setEnabled(False)
            panel.set_message(self.translate(str(exc)))
            return False
        self.clear_preview(render=False)
        if self.edit_id is None:
            manager.promote_current_sketch(allow_empty=True, draft=(base, self.receiver))
        manager.history_selection = None
        manager.flush_history_tools(candidate=candidate)
        manager.record_sketch_constraint_change(candidate, before_graph=base)
        return True


class PointSurfacePanel(SketchModifierPanel):
    def __init__(self, session, done, translate):
        self.finish = done
        self.translate = translate
        super().__init__(translate(session.title()),
                         translate('Apply Relink' if session.repair_id is not None else 'Apply Projection'), done)
        self.session = session
        self.setProperty('ownsReviewStatus', True)
        self.done_button.setText(translate('Cancel'))
        if getattr(session,'original_ray',None) is not None:
            locked = QtWidgets.QLabel(translate('Keep the original source point and projection direction. Choose only a replacement face.'))
            locked.setWordWrap(True)
            self.form.addRow(locked)
        if session.last_point is not None:
            previous = translate('Last saved point: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.').format(
                **dict(zip('xyz', session.last_point, strict=True)))
            self.saved = QtWidgets.QLabel(previous)
            self.saved.setObjectName('pointSurfaceLastSaved')
            self.saved.setTextFormat(QtCore.Qt.PlainText)
            self.saved.setWordWrap(True)
            self.form.addRow(self.saved)
        self.source = self.combo('pointSurfaceSource', session.source_label())
        self.point = self.combo('pointSurfacePoint', session.point_label())
        self.pick_point = self._button(translate('Pick Point in Viewport'), lambda: self.call('toggle_point_pick'))
        self.pick_point.setObjectName('pointSurfacePickPoint')
        self.form.addRow(self.pick_point)
        self.target = self.combo('pointSurfaceTarget', 'Target geometry')
        self.face = self.combo('pointSurfaceFace', session.face_field)
        self.pick_face = self._button(translate('Pick Face in Viewport'), lambda: self.call('toggle_face_pick'))
        self.pick_face.setObjectName('pointSurfacePickFace')
        self.form.addRow(self.pick_face)
        self.direction = None
        if session.repair_id is None:
            self.direction = PointProjectionDirection(
                translate,tuple(point_axis_choices(session.graph,session.receiver)),
                point_geometry_choices(session.graph,session.receiver) if session.allows_geometry_direction else (),
                lambda:session.graph)
            if session.numerical_targets:
                self.direction.mode.addItem(translate('Closest Point (numerical)'), 'numerical')
                if session.numerical_mode:
                    self.direction.mode.setCurrentIndex(self.direction.mode.findData('numerical'))
            self.label_field(translate('Projection Direction'), self.direction)
            self.direction.changed.connect(self.sync_projection_mode)
            if self.direction.geometry_source is not None:
                self.direction.geometry_source.pick_requested.connect(session.start_direction_guide_pick)
                self.direction.geometry_source.pick_cancelled.connect(self.refresh)
        self.keep_link = QtWidgets.QCheckBox(translate('Projection Link'))
        self.keep_link.setChecked(True)
        self.keep_link.setEnabled(session.repair_id is None and not session.numerical_mode)
        self.keep_link.setToolTip(translate('Numerical closest points must remain linked references.'
                                          if session.numerical_mode else
                                          'Uncheck to keep the exact world-space point independent of the source.'))
        self.form.addRow(self.keep_link)
        for combo, options in ((self.source, session.sources), (self.target, session.targets)):
            for position, (key, (name, _)) in enumerate(options.items(), 1):
                label = (translate('Construction point: {name}').format(name=name)
                         if combo is self.source and options[key][1] == (DATUM_PICK_ITEM,) else name)
                combo.addItem(f'{position}. {label}', key)
            if len(options) == 1:
                combo.setCurrentIndex(1)
        self.source.setEnabled(not session.source_locked)
        self.point.setEnabled(not session.source_locked)
        self.target.setEnabled(not session.target_locked)
        self.face.setEnabled(not session.target_locked)
        self.source.currentIndexChanged.connect(self.sync_source)
        self.target.currentIndexChanged.connect(self.sync_target)
        self.point.currentIndexChanged.connect(self.refresh)
        self.face.currentIndexChanged.connect(self.refresh)
        self.sync_source()
        self.sync_target()

    def combo(self, key, label):
        combo = QtWidgets.QComboBox()
        combo.setObjectName(key)
        combo.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(12)
        self.label_field(self.translate(label), combo)
        combo.addItem(self.translate('Select…'), None)
        return combo

    def sync_projection_mode(self):
        if self.direction is None:
            return
        numerical=self.direction.mode.currentData()=='numerical'
        if numerical:
            self.keep_link.setChecked(True)
        self.keep_link.setEnabled(not numerical)
        self.keep_link.setToolTip(self.translate('Numerical closest points must remain linked references.'
                                  if numerical else 'Uncheck to keep the exact world-space point independent of the source.'))
        old_target,old_face=self.target.currentData(),self.face.currentData()
        if self.session.set_numerical_mode(numerical):
            with QtCore.QSignalBlocker(self.target),QtCore.QSignalBlocker(self.face):
                self.target.clear()
                self.target.addItem(self.translate('Select…'),None)
                for position,(key,(name,_)) in enumerate(self.session.targets.items(),1):
                    self.target.addItem(f'{position}. {name}',key)
                previous=self.target.findData(old_target)
                if old_target is not None and previous>0:
                    self.target.setCurrentIndex(previous)
                elif len(self.session.targets)==1:
                    self.target.setCurrentIndex(1)
                self.face.clear()
                self.face.addItem(self.translate('Select…'),None)
                target=self.target.currentData()
                for index in self.session.targets.get(target,('',()))[1]:
                    self.face.addItem(self.session.label_face(target,index),index)
                if target==old_target and old_face is not None and (index:=self.face.findData(old_face))>0:
                    self.face.setCurrentIndex(index)
        self.refresh()

    def sync_source(self):
        with QtCore.QSignalBlocker(self.point):
            self.point.clear()
            self.point.addItem(self.translate('Select…'), None)
            options = self.session.point_options(self.source.currentData())
            for name, label in options:
                self.point.addItem(label, name)
            if len(options) == 1 and (self.session.source_locked or options[0][0] == DATUM_PICK_ITEM):
                self.point.setCurrentIndex(1)
        self.refresh()

    def sync_target(self):
        with QtCore.QSignalBlocker(self.face):
            self.face.clear()
            self.face.addItem(self.translate('Select…'), None)
            indices = self.session.targets.get(self.target.currentData(), ('', ()))[1]
            for index in indices:
                self.face.addItem(self.session.label_face(self.target.currentData(), index), index)
            if self.session.target_locked and len(indices) == 1:
                self.face.setCurrentIndex(1)
        self.refresh()

    def vector(self, graph):
        return self.direction.input_for(graph) if self.direction is not None else None

    def choice(self):
        return tuple(combo.currentData() for combo in (self.source, self.point, self.target, self.face))

    def confirm(self):
        if self.session is None or not self.session.confirm():
            return False
        self.finish()
        return True
