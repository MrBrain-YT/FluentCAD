from contextlib import contextmanager
from copy import deepcopy
from typing import Union
import secrets

from pyvistaqt import QtInteractor
import pyvista as pv
import numpy as np
import build123d as cad_core
import vtk

from utils.utils import Picking
from UI.model.modeling_orientation import DEFAULT_MODELING_ORIENTATION, view_isometric
from UI.model.seed_boundary import SeedBoundaryIncidenceCache
from UI.model.volume_boundary import VolumeBoundaryBounds
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.cad_face_cells import CADFaceCache
from UI.model.cad_pick_locator import CADPickLocators
from UI.main.body_coloring import BodyTopology
from UI.model.body_appearance import DEFAULT_BODY_COLOR
from utils.utils import is_contour_closed_by_angles
from UI.model.tools.Line import Line
from UI.model.tools.Circle import Circle
from UI.model.tools.PointCircle import PointCircle
from UI.model.tools.SketchPoint import SketchPoint
from UI.model.tools.Slot import Slot
from UI.model.tools.ArcTools import CenterArc, EllipseArc
from UI.model.tools.Curve import Curve
from UI.model.tools.Ellipse import Ellipse
from UI.model.tools.StraightShape import StraightShape
from UI.model.tools.Spline import Spline
from UI.model.profiles import build_profiles, indexed_sketch_edges, sketch_edges, split_edges
from UI.model.solid_operations import build_extrusion, build_revolution, build_primitive
from UI.model.operation_geometry import extrusion_target, revolution_axis, revolution_limit
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.sketch_origin_support import ORIGIN_NORMALS, origin_support_parameters
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.edge_selection import nearest_screen_edge, nearest_screen_polyline, ScreenEdgeCache
from UI.model.selection_window import LassoWindow, SelectionWindow
from UI.model.scene_selection_filters import DEFAULT_SCENE_FILTERS, WORK_GEOMETRY_TYPES
from UI.model.project_selection import ProjectSelection
from UI.model.object_visibility import ObjectVisibility, project_object_category
from UI.model.look_at import LookTarget
from UI.model.incremental_move import validate_move_increments
from UI.model.sketch_constraints import (
    add_automatic_coincidences, arc_placement_constraints, line_placement_constraints, line_points, segment_reference,
)
from UI.model.sketch_arc_snap import arc_start_supports, nearest_arc_start
from UI.model.sketch_line_snap import (POINT_SNAPS, PROJECTED_ORIGIN_COINCIDENT, TANGENCY_SNAPS,
                                     collect_line_snaps, draft_line_segments, resolve_line_placement)
from UI.model.sketch_tangent_snap import circle_center_name, draft_tangent_curves
from UI.model.transforms import body_index_for_face
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.timeline import Timeline
from UI.model.sketch_edit_history import SketchEditHistory

SELECTION_COLOR = '#63acff'
HOVER_COLOR = '#a0d7ff'
ORIGIN_PLANE_SIZE = .6
ORIGIN_PLANE_GAP = .075

class ActionManager(SketchEditHistory):
    
    def __init__(self, plotter):
        self.plotter:Union[QtInteractor, pv.Plotter] = plotter
        self.highlight_renderer = getattr(plotter, 'renderer', None)
        self.init_parameters()
        
    def init_parameters(self):
        self.document_units = 'mm'
        self.dimension_precision = (3, 3)
        self.auto_look_at_sketch = True
        self.auto_project_reference_edges = False
        self.auto_project_coplanar_geometry = False
        self.scene_filters = set(DEFAULT_SCENE_FILTERS)
        self.scene_work_geometry_types = WORK_GEOMETRY_TYPES
        self.selection_through = True
        self.selection_shape = 'window'
        self.scene_priority = 'auto'
        self.selection_color = SELECTION_COLOR
        self.object_visibility = ObjectVisibility()
        self.move_increments = validate_move_increments(None)
        self._temporary_origin_planes = False
        self.start_helper_planes = []
        self.origin_plane_outlines = {}
        self.origin_outline_observer = None
        self.construction_planes = []
        self.removed_project_objects = {}
        self.visible_datum_planes = set()
        from UI.model.datum_plane_labels import DatumPlaneLabels
        self.datum_plane_labels = DatumPlaneLabels()
        self.sketchs_data = {}
        self.activated_sketch_id:int = None # editing sketch id
        
        self.active_tool = None
        self.current_part = None
        self.undo_stack = []
        self.redo_stack = []
        self.timeline = Timeline()
        self.parametric_graph = None
        self.marker_edit = None
        self.parametric_sketch_id = None
        self.sketch_spatial_by_feature = {}
        self.sketch_spatial_actors = []
        self.sketch_point_actors = []
        self.sketch_curve_sources = {}
        self.sketch_link_preselection = {}
        self.history_edit_id = None
        self.history_edit_graph = None
        self._insert_sketch_step = None
        self._history_snap_cache = None
        self.history_origin_is_new = False
        self.history_edit_actors = []
        self.history_spline_frames = {}
        self.history_point_actors = {}
        self.history_reference_points = []
        self.history_link_actors = {}
        self.history_mirror_point_actors = {}
        self.history_entity_actors = {}
        self.history_text_entities = set()
        self.history_segment_actors = {}
        self.history_dimension_labels = {}
        self.history_dimension_lines = {}
        self.history_dimension_text = {}
        self.history_dimension_editor_index = None
        self.history_dimension_drag = None
        self.history_dimension_projection = None
        self.history_constraint_labels = {}
        self.history_constraint_sources = {}
        self.history_fixed_curves = set()
        self.history_solved_curves = set()
        self._sketch_light = False
        self.history_free_curves = set()
        from UI.model.sketch_constraint_badges import ConstraintBadges
        from UI.model.sketch_offset_badges import OffsetBadges
        from UI.model.sketch_pattern_badges import PatternBadges
        self.history_constraint_badges = ConstraintBadges(self.plotter)
        self.history_offset_badges = OffsetBadges(self.plotter)
        self.history_pattern_badges = PatternBadges(self.plotter)
        self._constraint_changes, self._constraint_redos = [], []
        self.sketch_display = dict(points=True, dimensions=True, constraints=True, construction=True, projected=True, profiles=True)
        self.sketch_modifier = None
        self.history_selection_items = []
        self.history_selected_segments = []
        self._sketch_selection_attempt = None
        self.history_drag_name = None
        self.history_drag_start = None
        self._point_drag = None
        self.sketch_plane_support = None
        self.sketch_plane_surface_witness = None
        self._auto_projected_source = None
        self._sketch_hidden_body = None
        self._insert_sketch_body = None
        self.graph_undo = []
        self.graph_redo = []
        self.legacy_migration_redo = None
        self.timeline_callback = lambda: None
        self.sketch_activity_callback = lambda: None
        self.sketch_annotations_callback = lambda _feature: None
        self.active_component_occurrence = None
        self.modeling_orientation = DEFAULT_MODELING_ORIENTATION
        self.cube_front = 0
        self.project_selection = ProjectSelection(self, SELECTION_COLOR)
        self.sketch_editing = False
        self.pending_sketch = False
        self.construction_mode = False
        self.centerline_mode = False
        self.profiles = []
        self.sketch_edge_actors = []
        self.sketch_intersection_points = []
        self.constraint_glyph_actor = None
        self.selecting_sketch_plane = False
        self.profile_selection_callback = None
        self.selecting_multiple_profiles = False
        self.selected_profile_index = None
        self.selected_scene_actors = {}
        self.selected_vertices = {}
        self.interaction_locked = False
        self.operation_scene_click = None
        self.operation_scene_hover = None
        self.operation_scene_release = None
        self.section_obscures_pick = None
        self.selected_edge_indices = set()
        self.edge_selection_actors = []
        self.status_callback = lambda message: None
        self._adjusting_clipping = False
        self._clipping_edit_depth = 0
        self._clipping_pending = False
        self.active_normal = np.array([0, 0, 1]) # Normal for connect z axis for drow sketch
        self.active_center = np.array([0, 0, 0]) # center point in active sketch
        self.u_axis = np.array([1., 0., 0.])
        self.v_axis = np.array([0., 1., 0.])
        self.grid_step = 1.0  # fixed model-space grid and snap spacing
        self.grid_visible = True
        self._sketch_grid_stamp = None
        self._sketch_grid_actor = None
        self.snap_to_grid = True
        self.snap_to_points = True

        self.sketch_grid_observer_id:int # object for run callback for change grid size
        
        self.selected_actor_name = None  # Имя текущего выделенного объекта
        
        self.sketch_profiles = []    # Список мешей (актеров) профилей на сцене
        self.selected_profile_indices = []
        
        self.cell_picker = vtk.vtkCellPicker()
        self.cell_picker.SetTolerance(0.0005)
        self.cell_picker.PickFromListOn()
        self._hover_cell_picker = vtk.vtkCellPicker()
        self._hover_cell_picker.SetTolerance(0.)
        self._hover_cell_picker.PickFromListOn()
        self._hover_locators = CADPickLocators(capacity=2)
        self._face_cache = CADFaceCache()
        self._screen_edges = ScreenEdgeCache()
        self._selection_body_groups = None
        self._seed_boundary_cache = SeedBoundaryIncidenceCache()
        self._volume_boundary_bounds = VolumeBoundaryBounds()
        self._canonical_body_mesh = None
        self.hover_target = None
        self.hover_actor = None
        self.paint_preview_actors = []
        self.paint_preview_faces = set()
        self._pick_part = None
        self.selected_id = -1
        
        self.highlight_actor = None
        self.timeline_geometry_actor = None
        self.timeline_curve_actor = None
        self._timeline_geometry_source = None
        self._timeline_geometry_display = None
        self.selected_face_id = -1
        self.selected_face_ids = set()
        
    def activate_sketch_mode(self, *, use_preselection=False, for_component=False):
        from UI.model.design_intent import ASSEMBLY_DESIGN, ASSEMBLY_MODEL_NOTICE

        if getattr(self.parametric_graph, 'design_intent', None) == ASSEMBLY_DESIGN:
            self.status_callback(ASSEMBLY_MODEL_NOTICE)
            return False
        if self.active_component_occurrence is not None:
            from UI.model.component_graph import COMPONENT_CONTEXT_UNSUPPORTED
            from UI.model.component_sketch_scope import sketch_scope_for

            if not for_component:
                self.status_callback(COMPONENT_CONTEXT_UNSUPPORTED)
                return
            try:
                sketch_scope_for(self.parametric_graph, self.active_component_occurrence)
            except ValueError as exc:
                self.status_callback(str(exc))
                return False
        support = self._preselected_sketch_support() if use_preselection else None
        self.sketch_link_preselection = self._capture_sketch_link_selection()
        self.sketch_plane_support = None
        self.sketch_plane_surface_witness = None
        self.clear_scene_selection(render=False)
        self.profile_selection_callback = None
        self.selecting_multiple_profiles = False
        if support is not None:
            kind, value = support
            if kind in ('face', 'surface_plane'):
                try:
                    if kind == 'surface_plane':
                        self.start_sketch_on_surface(value)
                    else:
                        self.start_sketch_on_face(value)
                    return
                except ValueError as exc:
                    self.status_callback(str(exc))
            else:
                self._start_sketch(np.asarray(value.normal), np.asarray(value.center))
                return
        self.selecting_sketch_plane = True
        self._begin_sketch_plane_visibility()
        self.timeline_callback()
        self.status_callback("Select an origin plane, construction plane, or planar face.")

    def _planar_sketch_face(self, face_id):
        faces = self.current_part.faces() if self.current_part is not None else ()
        if 0 <= face_id < len(faces) and faces[face_id].geom_type == cad_core.GeomType.PLANE:
            return faces[face_id]
        return None

    def _preselected_sketch_support(self):
        if len(self.selected_face_ids) == 1 and not (
                self.selected_edge_indices or self.selected_vertices or self.selected_scene_actors
                or self.selected_profile_indices or self.project_selection.outlines):
            face_id, = self.selected_face_ids
            body = self.plotter.actors.get('main_part')
            if body is not None and body.GetVisibility() and self._planar_sketch_face(face_id) is not None:
                return 'face', face_id
        if (self.selected_face_ids or self.selected_edge_indices or self.selected_vertices
                or self.selected_profile_indices):
            return None
        names = self.project_plane_names()
        keys = set(self.project_selection.outlines)
        if (self.active_component_occurrence is None and not self.selected_scene_actors and len(keys) == 1
                and next(iter(keys))[0] == 'surface_body'):
            try:
                surfaces = self.project_selection.selected_native_surfaces()
                if len(surfaces) == 1 and self.visible_planar_surface(surfaces[0].identity) is not None:
                    return 'surface_plane', surfaces[0].identity
            except ValueError:
                return None
        picked = {actor: key for key, name in names.items()
                  if (actor := self.plotter.actors.get(name)) is not None
                  and actor.GetVisibility() and self._look_at_plane(key) is not None}
        for actor in self.selected_scene_actors:
            if actor not in picked:
                return None
            keys.add(picked[actor])
        if len(keys) == 1:
            key, = keys
            if key in names and self.object_visibility.visible(project_object_category(self, key)):
                plane = self._look_at_plane(key)
                if plane is not None:
                    return 'plane', plane
        return None

    def cancel_pending_selection(self):
        if self.selecting_sketch_plane:
            self.selecting_sketch_plane = False
            self.sketch_link_preselection.clear()
            self._end_sketch_plane_visibility()
            self.plotter.render()
            self.timeline_callback()
            self.status_callback("Plane selection cancelled.")
            return True
        if self.profile_selection_callback is not None:
            self.profile_selection_callback = None
            self.selecting_multiple_profiles = False
            self.finish_profile_visibility('reselect', render=True)
            self.status_callback("Profile selection cancelled.")
            return True
        if self.sketch_editing and self.history_selection_items and self.scene_selection_enabled():
            self.set_history_selection([])
            return True
        if not self.sketch_editing and (self.selected_face_ids or self.selected_edge_indices or self.selected_vertices
                                        or self.selected_profile_indices or self.selected_scene_actors
                                        or self.project_selection.outlines or self.project_selection.components):
            self.clear_scene_selection()
            return True
        return False

    def show_profile_selection_geometry(self, feature_id, reason, *, additional=()):
        if self.object_visibility.visible('sketch'):
            return False
        actors = self.plotter.actors
        sketch_ids = {feature_id, *additional}
        self.object_visibility.reveal(reason, [
            *(actors.get(entry['name']) for entry in self.profiles if entry.get('sketch_id') in sketch_ids),
            *(actor for identity in sketch_ids for actor in self.sketch_spatial_by_feature.get(identity, ())),
        ])
        self.refresh_camera_clipping()
        self.plotter.render()
        return True

    def finish_profile_visibility(self, reason, *, render=False):
        if self.object_visibility.reveal(reason) and render:
            self.refresh_camera_clipping()
            self.plotter.render()

    def request_profile_selection(self, callback, multiple=False):
        self.profile_selection_callback = callback
        self.selecting_multiple_profiles = multiple
        self.status_callback("Click profiles to toggle selection. Press Enter to apply." if multiple
                             else "Click a sketch profile to continue.")

    def finish_profile_selection(self):
        if not self.selecting_multiple_profiles or self.profile_selection_callback is None:
            return False
        if not self.selected_profile_indices:
            self.status_callback('Select at least one profile.')
            return True
        callback, self.profile_selection_callback = self.profile_selection_callback, None
        self.selecting_multiple_profiles = False
        try:
            callback(tuple(self.selected_profile_indices))
        finally:
            self.finish_profile_visibility('reselect', render=True)
        return True

    def _pick_actor(self, actors, tolerance=0.0005):
        actors = [actor for actor in actors if actor is not None]
        if not actors:
            return None
        picker = vtk.vtkCellPicker()
        picker.SetTolerance(tolerance)
        picker.PickFromListOn()
        for actor in actors:
            picker.AddPickList(actor)
        x, y = self.plotter.iren.get_event_position()
        picker.Pick(x, y, 0, self.plotter.renderer)
        return picker if picker.GetCellId() >= 0 else None

    def _look_at_plane(self, key):
        kind, identity = key
        if kind == 'origin':
            return LookTarget((0., 0., 0.), ORIGIN_NORMALS[identity])
        if kind == 'datum' and self.parametric_graph is not None:
            from UI.model.joint_origin import JointOrigin, live_joint_frame
            geometry = self.parametric_graph.results.get(identity)
            if isinstance(geometry, JointOrigin):
                frame = live_joint_frame(self.parametric_graph, identity)
                return LookTarget(tuple(frame.origin), tuple(frame.z_dir), tuple(frame.y_dir)) if frame is not None else None
            if isinstance(geometry, cad_core.Plane):
                return LookTarget(tuple(geometry.origin), tuple(geometry.z_dir))
        if kind == 'construction':
            plane = next((plane for plane in self.construction_planes if plane['name'] == identity), None)
            if plane is not None:
                normal = np.asarray(plane['normal'] if plane['base'] == 'face' else
                                    ORIGIN_NORMALS[plane['base']], dtype=float)
                center = np.asarray(plane.get('origin', (0., 0., 0.))) + normal * plane['offset']
                return LookTarget(tuple(center), tuple(normal))
        return None

    def look_at_selection_target(self, view_normal):
        if self.selected_profile_index is not None and 0 <= self.selected_profile_index < len(self.profiles):
            return LookTarget.from_face(self.profiles[self.selected_profile_index]['face'])
        if self.current_part is not None:
            if self.selected_face_id >= 0:
                faces = self.current_part.faces()
                if self.selected_face_id < len(faces):
                    return LookTarget.from_face(faces[self.selected_face_id])
            if len(self.selected_edge_indices) == 1:
                edges = self.current_part.edges()
                index, = self.selected_edge_indices
                if 0 <= index < len(edges) and edges[index].geom_type.name == 'LINE':
                    edge = edges[index]
                    return LookTarget.from_line(tuple(edge.center()), tuple(edge.position_at(0)),
                                                tuple(edge.position_at(1)), view_normal)
        if self.plotter is not None:
            actors = self.plotter.actors
            selected = set(self.project_selection.outlines)
            selected.update(key for key, name in self.project_plane_names().items()
                            if (actor := actors.get(name)) is not None and actor in self.selected_scene_actors)
            if len(selected) == 1:
                key, = selected
                if self.object_visibility.visible(project_object_category(self, key)):
                    return self._look_at_plane(key)
        return None

    def look_at_target_at_pixel(self, pixel):
        actors = self.plotter.actors
        planes = {actor: key for key, name in self.project_plane_names().items()
                  if (actor := actors.get(name)) is not None and self._look_at_plane(key) is not None}
        profiles = {actor: entry['face'] for entry in self.profiles if not entry.get('temporary')
                    and (actor := actors.get(entry['name'])) is not None}
        body = actors.get('main_part')
        picker = vtk.vtkCellPicker()
        picker.SetTolerance(.004)
        picker.PickFromListOn()
        for actor in (*planes, *profiles, body):
            if actor is not None and actor.GetVisibility() and actor.GetPickable():
                picker.AddPickList(actor)
        if not picker.Pick(*pixel, 0, self.plotter.renderer):
            return None
        actor = picker.GetActor()
        if actor in planes:
            return self._look_at_plane(planes[actor])
        if actor in profiles:
            return LookTarget.from_face(profiles[actor])
        if actor == body and self.current_part is not None:
            if self.section_obscures_pick is not None and self.section_obscures_pick(
                    self.plotter.renderer, pixel, picker.GetPickPosition()):
                return None
            data = actor.GetMapper().GetInput().GetCellData().GetArray('face_id')
            index = picker.GetCellId()
            if data is not None and 0 <= index < data.GetNumberOfTuples():
                face_index = data.GetValue(index)
                faces = self.current_part.faces()
                if 0 <= face_index < len(faces):
                    return LookTarget.from_face(faces[face_index])
        return None

    def press_pull_target(self):
        """Pick only visible profiles and solid geometry, independent of global selection mode."""
        actors = self.plotter.actors
        body = actors.get('main_part') if self.current_part is not None else None
        profiles = {actor: index for index, profile in enumerate(self.profiles)
                    if not profile.get('temporary') and (actor := actors.get(profile['name'])) is not None
                    and actor.GetVisibility()}
        choices = list(profiles)
        if body is not None and body.GetVisibility():
            choices.append(body)
        picker = self._pick_actor(choices)
        if picker is None:
            return None
        actor = picker.GetActor()
        if actor in profiles:
            return 'profile', profiles[actor], tuple(picker.GetPickPosition())
        if body is None or actor != body:
            return None
        if self.section_obscures_pick is not None and self.section_obscures_pick(
                self.plotter.renderer, self.plotter.iren.get_event_position(), picker.GetPickPosition()):
            return None
        mesh = body.GetMapper().GetInput()
        cell = picker.GetCellId()
        data = mesh.GetCellData().GetArray('face_id') if mesh is not None else None
        if data is None or not 0 <= cell < data.GetNumberOfTuples():
            return None
        face = int(data.GetValue(cell))
        if not 0 <= face < len(self.current_part.faces()):
            return None
        edge = self._edge_on_face(face, tolerance=8.)
        return ('edge', edge, None) if edge is not None else ('face', face, None)

    def visible_independent_surface_sources(self):
        from UI.model.surface_body import SurfaceBody

        scene = self.project_selection.surface_scene
        if (scene is None or self.parametric_graph is None or scene.timeline_end is not None
                or self.active_component_occurrence is not None):
            return ()
        return tuple(source for source in scene.selection_sources(self.parametric_graph)
                     if isinstance(source.native, SurfaceBody)
                     and self.object_visibility.visible(project_object_category(self, ('surface_body', source.identity))))

    def visible_planar_surface(self, identity):
        return next((source for source in self.visible_independent_surface_sources()
                     if source.identity == identity and source.native.face.geom_type == cad_core.GeomType.PLANE), None)

    def _pick_sketch_support(self):
        actors = [self.plotter.actors.get(name) for name in self.start_helper_planes]
        actors += [self.plotter.actors.get(plane["name"]) for plane in self.construction_planes]
        if self.parametric_graph is not None:
            actors.extend(self.plotter.actors.get(self.datum_actor_name(key))
                          for key in self.visible_datum_planes
                          if isinstance(self.parametric_graph.results.get(key), cad_core.Plane))
        return self.pick_plane_support_geometry(actors)

    def pick_plane_support_geometry(self, guide_actors=(), *, require_unique_surface=False):
        body = self.plotter.actors.get("main_part")
        surfaces = self.visible_independent_surface_sources()
        pickability = [(source.actor, source.actor.GetPickable()) for source in surfaces]
        try:
            for surface_actor, _ in pickability:
                surface_actor.PickableOn()
            picker = self._pick_actor([*guide_actors, body, *(source.actor for source in surfaces)])
            if require_unique_surface and picker is not None and any(
                    picker.GetActor() == source.actor for source in surfaces):
                point = np.asarray(picker.GetPickPosition())
                for source in surfaces:
                    if source.actor == picker.GetActor():
                        continue
                    alternate = self._pick_actor([source.actor])
                    if alternate is not None and np.linalg.norm(point - alternate.GetPickPosition()) <= 1.e-7:
                        raise ValueError('Coincident surfaces overlap at this pick. Select the intended surface in the Browser.')
        finally:
            for surface_actor, previous in pickability:
                surface_actor.SetPickable(previous)
        if picker is None:
            return None, None
        actor = picker.GetActor()
        if body is not None and actor == body:
            if self.section_obscures_pick is not None and self.section_obscures_pick(
                    self.plotter.renderer, self.plotter.iren.get_event_position(), picker.GetPickPosition()):
                return None, None
            data = actor.GetMapper().GetInput().GetCellData().GetArray("face_id")
            cell = picker.GetCellId()
            if data is not None and 0 <= cell < data.GetNumberOfTuples():
                return ('face', data.GetValue(cell)), picker
            return None, None
        for source in surfaces:
            if actor == source.actor:
                if self.section_obscures_pick is not None and self.section_obscures_pick(
                        self.plotter.renderer, self.plotter.iren.get_event_position(), picker.GetPickPosition()):
                    return None, None
                return ('surface_plane', source.identity), picker
        return ('actor', actor), picker

    def _select_sketch_plane(self):
        target, picker = self._pick_sketch_support()
        if target is None:
            return
        kind, value = target
        if kind == 'face':
            try:
                self.start_sketch_on_face(value, getattr(picker, 'GetPickPosition', lambda: None)())
            except ValueError as exc:
                self.status_callback(str(exc))
        elif kind == 'surface_plane':
            try:
                self.start_sketch_on_surface(value)
            except ValueError as exc:
                self.status_callback(str(exc))
        else:
            for name, normal in ORIGIN_NORMALS.items():
                if value == self.plotter.actors.get(f'helper_{name}'):
                    self._start_sketch(np.asarray(normal, dtype=float), np.zeros(3))
                    return
            mesh = pv.wrap(value.GetMapper().GetInput())
            self.on_plane_selected(mesh)

    def start_sketch_on_surface(self, identity):
        from UI.model.surface_construction_axis import planar_surface_selection, resolve_planar_surface

        source = self.visible_planar_surface(identity)
        if source is None:
            raise ValueError('Choose a visible independent planar surface for the sketch.')
        selection = planar_surface_selection(source)
        plane = resolve_planar_surface(selection, self.parametric_graph.results)
        self.sketch_plane_support = (identity, selection)
        self.sketch_plane_surface_witness = source.native
        displayed = self._visible_sketch_projection_sources() if self.auto_project_coplanar_geometry else ()
        self._start_sketch(tuple(plane.z_dir), tuple(plane.origin), x_dir=tuple(plane.x_dir))
        self._apply_supported_sketch_auto_projection(displayed)

    def start_sketch_on_face(self, face_id, point=None):
        occurrence = self.active_component_occurrence
        if occurrence is not None and self.project_selection.component_at_face(face_id) != occurrence:
            raise ValueError('Select a planar face owned by the active component.')
        face = self._planar_sketch_face(face_id)
        if face is None:
            raise ValueError('Choose a planar face.')
        center = np.asarray(tuple(face.center()) if point is None or self.parametric_graph is not None else point)
        self.sketch_plane_surface_witness = None
        if self.parametric_graph is not None:
            source_id = self.parametric_graph.latest_solid_id
            reference = make_reference(source_id, self.current_part, 'face', face_id,
                                       self.parametric_graph.body_names.get(source_id), anchor=point)
            self.sketch_plane_support = (source_id, reference)
        displayed = (self._visible_sketch_projection_sources()
                     if self.parametric_graph is not None and self.auto_project_coplanar_geometry else ())
        self._start_sketch(np.asarray(tuple(face.normal_at())), center)
        self._apply_supported_sketch_auto_projection(displayed, reference_face=self.auto_project_reference_edges)

    def _apply_supported_sketch_auto_projection(self, displayed, *, reference_face=False):
        if self.parametric_graph is None or not (reference_face or displayed):
            return
        from UI.model.sketch_automatic_projection import project_coplanar_sketch_edges

        draft, identifier = self.new_sketch_candidate(allow_empty=True)
        boundary = self._auto_project_face_sketch(draft, identifier) if reference_face else False
        curves = project_coplanar_sketch_edges(boundary or draft, identifier, displayed) if displayed else False
        if not (boundary or curves):
            return
        source = self.parametric_graph
        before = source.to_data()
        self.promote_current_sketch(allow_empty=True, draft=(curves or boundary, identifier))
        self._auto_projected_source = (source, before)
        if curves and boundary:
            self.status_callback('Reference face edges and visible coplanar curves projected into the new sketch.')
        elif curves:
            self.status_callback('Visible coplanar geometry projected into the new sketch.')
        else:
            self.status_callback('Reference face edges projected into the new sketch.')

    def _select_profile(self, toggle=False, picked_actor=None, *, occlude_with_solid=False):
        actors = [self.plotter.actors.get(profile["name"]) for profile in self.profiles]
        anchor = None
        if picked_actor is None:
            targets = [*actors]
            if occlude_with_solid and (body := self.plotter.actors.get('main_part')) is not None:
                targets.append(body)
            picker = self._pick_actor(targets)
            if picker is None:
                return False
            picked_actor = picker.GetActor()
            anchor = getattr(picker, 'GetPickPosition', lambda: None)()
        actor = picked_actor
        index = next((i for i, candidate in enumerate(actors) if candidate == actor), None)
        if index is None:
            return False
        if anchor is not None:
            self.profiles[index]['pick_point'] = anchor
        if self.profile_selection_callback is not None and not self.selecting_multiple_profiles:
            self.selected_profile_indices = [index]
        elif toggle or self.selecting_multiple_profiles or self.control_modifier_active():
            if index in self.selected_profile_indices:
                self.selected_profile_indices.remove(index)
            else:
                self.selected_profile_indices.append(index)
        else:
            self.selected_profile_indices = [index]
        self._refresh_profile_selection(command=self.profile_selection_callback is not None)
        self.plotter.render()
        instruction = 'Press Enter to apply.' if self.selecting_multiple_profiles else 'Ctrl-click to change the selection.'
        self.status_callback(f"Profiles selected: {len(self.selected_profile_indices)}. {instruction}")
        callback = self.profile_selection_callback
        if callback is not None and not self.selecting_multiple_profiles:
            self.profile_selection_callback = None
            try:
                callback(index)
            finally:
                self.finish_profile_visibility('reselect', render=True)
        return True

    def _refresh_profile_selection(self, command=False):
        self.selected_profile_index = self.selected_profile_indices[0] if self.selected_profile_indices else None
        if self.plotter is None:
            return
        color = '#f39c12' if command else self.selection_color
        for i, profile in enumerate(self.profiles):
            candidate = self.plotter.actors.get(profile['name'])
            if candidate is not None:
                selected = i in self.selected_profile_indices
                candidate.prop.color = color if selected else "#3498db"
                candidate.prop.opacity = 0.7 if selected else 0.45

    def get_active_sketch_points(self, mode:str="raw_numpy") -> list:
        """Get activ sketch points

        Args:
            mode (str, optional): defaults to "raw_numpy".
            "raw" - list of points
            "raw_numpy" - list of numpy array points
            "complete" - lists of points (splitted by tools)
            "complete_local" - lists of points in local position in sketch

        Returns:
            list: points
        """
        current_sketch = self.sketchs_data.get(self.activated_sketch_id) or {"sketch_func": []}
        points = []
        for sketch_points_items in current_sketch["sketch_func"]:
            if mode == "complete":
                points.append(sketch_points_items.points)
            if mode == "complete_local":
                local_points = []
                for point in sketch_points_items.points:
                    local_points.append(self.get_local_pos_in_sketch(point))
                points.append(local_points)
            elif mode == "raw":
                points.extend(sketch_points_items.points)
            elif mode == "raw_numpy":
                points.extend(np.asarray(point) for point in sketch_points_items.points)
                
        return points
    
    def set_active_sketch_points(self, new_points:list[list[np.ndarray]]) -> list:
        """
        Set active sketch points
        """
        points = self.sketchs_data.get(self.activated_sketch_id, [])["sketch_func"]
        for tool_id in range(len(new_points)):
            new_pt = []
            for point in new_points[tool_id]:
                new_pt.append(point.tolist())
            points[tool_id].points.clear()
            points[tool_id].points.extend(new_pt)
    
    def get_active_sketch_profiles(self) -> list[pv.Actor]:
        current_sketch = self.sketchs_data.get(self.activated_sketch_id, [])
        return current_sketch["sketch_profiles"]
    
    def get_local_pos_in_sketch(self, p_on_plane, normal=None):
        return self.transform_to_local_vector_in_sketch(np.asarray(p_on_plane) - self.active_center, normal)

    def transform_to_local_vector_in_sketch(self, vector, normal=None):
        return np.array([np.dot(vector, self.u_axis), np.dot(vector, self.v_axis)])

    def get_global_pos_in_sketch(self, point_2d, normal=None):
        return self.active_center + point_2d[0] * self.u_axis + point_2d[1] * self.v_axis

    def get_current_sketch_data(self):
        return self.sketchs_data.get(self.activated_sketch_id)

    def _get_face_under_mouse(self, actor=None):
        # Исправляем координаты для 4K мониторов и масштабирования Windows
        # (Важно: берем координаты напрямую из интеркатора)
        x, y = self.plotter.iren.get_event_position()
        
        # Обновляем "белый список" объектов для поиска
        main_actor = self.plotter.actors.get("main_part") if actor is None else actor
        if not main_actor: return -1, None
        
        self.cell_picker.InitializePickList()
        self.cell_picker.AddPickList(main_actor) # Ищем ТОЛЬКО в этой детали
        
        # Выполняем поиск
        self.cell_picker.Pick(x, y, 0, self.plotter.renderer)
        
        cell_id = self.cell_picker.GetCellId()
        
        # Если не попали
        if cell_id < 0 or (self.section_obscures_pick is not None and self.section_obscures_pick(
                self.plotter.renderer, (x, y), self.cell_picker.GetPickPosition())):
            return -1, None

        # Получаем данные
        mesh = main_actor.GetMapper().GetInput()
        face_arr = mesh.GetCellData().GetArray("face_id")
        if not face_arr: return -1, None

        return face_arr.GetValue(cell_id), mesh

    def _face_for_hover(self, actor):
        """Fast exact interior face classification for single-face CAD meshes.

        Do not use the accelerated triangle ID or point for a modeling action.
        On other geometry, a miss, or while clipped, keep the tolerant picker.
        """
        if actor is not None and actor.GetVisibility() and actor.GetPickable():
            mapper = actor.GetMapper()
            mesh = mapper.GetInputDataObject(0, 0)
            renderer = self.plotter.renderer
            point = self.plotter.iren.get_event_position()
            if isinstance(mesh, vtk.vtkPolyData) and not mapper.GetNumberOfClippingPlanes() and renderer.IsInViewport(*point):
                if (mesh.GetNumberOfCells() >= self._hover_locators.minimum_cells and
                        self._face_cache.has_single_face(mesh)):
                    locator = self._hover_locators.locator(mesh)
                    if locator is not None:
                        picker = self._hover_cell_picker
                        picker.InitializePickList()
                        picker.AddPickList(actor)
                        picker.RemoveAllLocators()
                        picker.AddLocator(locator)
                        picker.Pick(*point, 0., renderer)
                        index = picker.GetCellId()
                        if 0 <= index < mesh.GetNumberOfCells() and not (
                            self.section_obscures_pick is not None and
                            self.section_obscures_pick(renderer, point, picker.GetPickPosition())
                        ):
                            return mesh.GetCellData().GetArray('face_id').GetValue(index)
        return self._get_face_under_mouse(actor)[0]

    def update_plotter(self, plotter):
        for badges in (self.history_constraint_badges, self.history_offset_badges, self.history_pattern_badges):
            if badges.plotter is not plotter:
                badges.close()
                badges.plotter = plotter
        self.plotter: Union[QtInteractor, pv.Plotter] = plotter
        # Qt handles camera gestures. VTK still supplies selection and drawing events.
        self.plotter.iren.style = vtk.vtkInteractorStyleUser()

        self.highlight_renderer = self.plotter.renderer

        # Add event listener
        self.plotter.iren.add_observer("MouseMoveEvent", self._on_hover)
        self.plotter.iren.add_observer("MouseMoveEvent", self._preview_history_drag)
        self.plotter.iren.add_observer("LeftButtonPressEvent", self._on_click)
        self.plotter.iren.add_observer("LeftButtonReleaseEvent", self._finish_history_drag)
        self.plotter.camera.AddObserver('ModifiedEvent', self.refresh_camera_clipping)

    def _viewport_overlay_renderer(self):
        overlay = getattr(self.plotter, '_fluent_overlay_renderer', None)
        if overlay is None:
            overlay = vtk.vtkRenderer()
            overlay.SetLayer(1)
            overlay.SetInteractive(0)
            overlay.SetBackgroundAlpha(0)
            # Keep the scene colors, but start with a fresh depth buffer.
            overlay.PreserveDepthBufferOff()
            render_window = self.plotter.ren_win
            render_window.SetNumberOfLayers(max(2, render_window.GetNumberOfLayers()))
            render_window.AddRenderer(overlay)
            self.plotter._fluent_overlay_renderer = overlay
        overlay.SetActiveCamera(self.plotter.renderer.GetActiveCamera())
        overlay.SetViewport(self.plotter.renderer.GetViewport())
        return overlay

    @contextmanager
    def defer_camera_clipping(self):
        """Fit clipping once after changing a camera pose, before picks or a render."""
        self._clipping_edit_depth += 1
        try:
            yield
        finally:
            self._clipping_edit_depth -= 1
            if not self._clipping_edit_depth and self._clipping_pending:
                self._clipping_pending = False
                self.refresh_camera_clipping()

    def refresh_camera_clipping(self, *args):
        renderer = getattr(self.plotter, 'renderer', None)
        if self._adjusting_clipping or renderer is None:
            return
        if self._clipping_edit_depth:
            self._clipping_pending = True
            return
        self._adjusting_clipping = True
        try:
            bounds = renderer.ComputeVisiblePropBounds()
            include = getattr(getattr(self, 'sketch_modifier', None), 'clipping_bounds', None)
            extra = include() if include is not None else None
            if extra is None and self.sketch_editing and not self.grid_visible:
                # With the grid off, a new plane may have no props yet. Keep
                # its depth in view for the first point and the tool preview.
                extra = np.repeat(self.active_center, 2)
            if extra is not None:
                if all(np.isfinite(bounds)) and all(bounds[i] <= bounds[i+1] for i in (0, 2, 4)):
                    bounds = tuple(min(a, b) if i % 2 == 0 else max(a, b)
                                   for i, (a, b) in enumerate(zip(bounds, extra, strict=True)))
                else:
                    bounds = extra
            if not all(np.isfinite(bounds)) or any(bounds[i] > bounds[i+1] for i in (0,2,4)):
                return
            camera = self.plotter.camera
            limits = np.asarray(bounds).reshape(3, 2)
            center = limits.mean(axis=1)
            half_size = (limits[:, 1] - limits[:, 0]) * .5
            origin = np.asarray(camera.GetPosition())
            forward = np.asarray(camera.GetDirectionOfProjection())
            depth = np.dot(center - origin, forward)
            radius = np.dot(half_size, abs(forward))
            reflection_far = (self.reflection_far_depth(camera)
                              if getattr(self, 'reflection_far_depth', None) is not None else None)
            if camera.GetParallelProjection():
                padding = max(radius * .05, 1e-6)
                # Orthographic projection can include geometry behind the
                # eye position while preserving screen scale and framing.
                far = depth + radius
                if reflection_far is not None:
                    far = max(far, reflection_far)
                camera.SetClippingRange(depth - radius - padding, far + padding)
                return
            renderer.ResetCameraClippingRange(bounds)
            near, far = camera.GetClippingRange()
            if np.isfinite(near) and np.isfinite(far) and far > 0:
                # A tiny near plane for *every* perspective view wastes most
                # of the depth buffer and makes CAD faces and their highlight
                # fight for the same pixels. Keep VTK's fitted plane unless
                # the nearest bounds or a camera inside the model need room.
                nearest = depth - radius
                safe_near = nearest * .9 if nearest > 0 else far * 1e-5
                if reflection_far is not None:
                    far = max(far, reflection_far)
                camera.SetClippingRange(max(1e-8, min(near, safe_near)), far * 1.2)
        finally:
            self._adjusting_clipping = False

    def control_modifier_active(self):
        iren = getattr(self.plotter, 'iren', None)
        interactor = getattr(iren, 'interactor', None)
        return bool(interactor.GetControlKey()) if interactor is not None else False

    def shift_modifier_active(self):
        iren = getattr(self.plotter, 'iren', None)
        interactor = getattr(iren, 'interactor', None)
        return bool(getattr(interactor, 'GetShiftKey', lambda: False)())

    def scene_selection_enabled(self):
        if (self.interaction_locked or self.selecting_sketch_plane or self.profile_selection_callback is not None
                or getattr(self, 'inline_spatial_session', None) is not None):
            return False
        if not self.sketch_editing:
            return True
        return (self.history_drag_name is None and (self.active_tool is None or not self.active_tool.is_drawing)
                and (self.sketch_modifier is None or self._selecting_sketch_sources())
                and (self.history_edit_id is not None or self.parametric_graph is not None or self.current_part is None))

    def _selecting_for_sketch_move(self):
        return getattr(self.sketch_modifier, 'command', None) == 'sketch_move'

    def _selecting_sketch_sources(self):
        return getattr(self.sketch_modifier, 'selecting_sources', False)

    def _prepare_sketch_selection(self):
        # Give completed drawing tools the same stable point names and entity
        # indices used by Move / Copy. The candidate remains inside this edit.
        data = self.get_current_sketch_data()
        tools = (data or {}).get('sketch_func', ())
        if tools:
            attempt = self.history_edit_id, tuple(map(id, tools))
            if attempt != self._sketch_selection_attempt:
                self._sketch_selection_attempt = attempt
                try:
                    if self.history_edit_id is None:
                        self.promote_current_sketch()
                    else:
                        self.flush_history_tools()
                    self.active_tool = None
                    self._sketch_selection_attempt = None
                except (ValueError, RuntimeError) as exc:
                    self.status_callback(str(exc))
        return self.history_edit_id is not None

    def sketch_point_drag_at(self, cursor):
        return ('point' in self.scene_filters and self.sketch_editing and self.sketch_modifier is None and self._prepare_sketch_selection()
                and self.history_constraint_at(cursor, include_dimensions=False) is None
                and self.history_offset_at(cursor) is None and self.history_pattern_at(cursor) is None
                and self._history_handle_at_cursor(cursor=cursor) is not None)

    def _scene_actors(self):
        actors = self.plotter.actors
        profiles = {actors[profile['name']]: index for index, profile in enumerate(self.profiles)
                    if profile['name'] in actors and 'profile' in self.scene_filters}
        from UI.model.joint_origin import JointOrigin

        other = []
        helper_planes = 'plane' in self.scene_filters
        work_types = self.scene_work_geometry_types if 'work_geometry' in self.scene_filters else ()
        if helper_planes:
            other.extend(actors.get(name) for name in self.start_helper_planes)
        if 'plane' in work_types:
            other.extend(actors.get(plane['name']) for plane in self.construction_planes)
        graph = self.parametric_graph
        for feature_id in self.visible_datum_planes:
            geometry = graph.results.get(feature_id) if graph is not None else None
            if isinstance(geometry, JointOrigin) or (
                    isinstance(geometry, cad_core.Plane)
                    and graph.construction_method(feature_id) == 'user_coordinate_system'):
                enabled = helper_planes
            elif isinstance(geometry, cad_core.Plane):
                enabled = 'plane' in work_types
            elif isinstance(geometry, cad_core.Axis):
                enabled = 'axis' in work_types
            elif isinstance(geometry, cad_core.Vector):
                enabled = 'point' in work_types
            else:
                enabled = False
            if enabled:
                other.append(actors.get(self.datum_actor_name(feature_id)))
        other.extend(actor for actor in self.sketch_spatial_actors
                     if ('point' if actor in self.sketch_point_actors else 'curve') in self.scene_filters)
        return profiles, [actor for actor in other if actor is not None]

    def _pick_scene_target(self, whole_body=False, *, hover=False):
        body = self.plotter.actors.get('main_part')
        if self.scene_priority == 'component':
            if body is None or not body.GetVisibility() or not body.GetPickable():
                return None
            face_id = self._face_for_hover(body) if hover else self._get_face_under_mouse(body)[0]
            identity = self.project_selection.component_at_face(face_id)
            return ('component', identity) if identity is not None else None
        profiles, other = self._scene_actors()
        if profiles or other:
            picker = self._pick_actor([*profiles, *other, body], tolerance=.006)
            if picker is not None:
                actor = picker.GetActor()
                for details in (self.sketch_point_actors, self.sketch_spatial_actors):
                    if actor in details:
                        break
                    detail = self._pick_actor([item for item in details if item in other], tolerance=.006)
                    if detail is not None and np.dot(
                            np.subtract(detail.GetPickPosition(), picker.GetPickPosition()),
                            self.plotter.camera.GetDirectionOfProjection()) <= .001:
                        actor = detail.GetActor()
                        break
                if actor != body:
                    return ('profile', profiles[actor]) if actor in profiles else ('actor', actor)
        face_id = self._face_for_hover(body) if hover and not profiles and not other else self._get_face_under_mouse()[0]
        if face_id < 0:
            return None
        if self.scene_priority == 'body' or 'body' in self.scene_filters and 'face' not in self.scene_filters:
            return 'body', face_id
        allow_vertex = self.scene_priority in ('auto', 'vertex')
        allow_edge = self.scene_priority in ('auto', 'edge')
        if not whole_body and self.current_part is not None:
            auto_face = self.scene_priority == 'auto' and 'face' in self.scene_filters
            vertex = (self._vertex_on_face(face_id, tolerance=4. if auto_face else 8.)
                      if allow_vertex and 'vertex' in self.scene_filters else None)
            if vertex is not None:
                return 'vertex', vertex
            edge = None
            if allow_edge and 'edge' in self.scene_filters:
                edge = self._edge_on_face(face_id, tolerance=8., allow_face=auto_face)
            if edge is not None:
                return 'edge', edge
        return ('face', face_id) if 'face' in self.scene_filters and self.scene_priority in ('auto', 'face') else None

    def scene_target_selected(self, target):
        if target is None:
            return False
        kind, value = target
        if kind == 'body':
            return self._solid_face_indices(value) <= self.selected_face_ids
        if kind == 'component':
            return value in self.project_selection.components
        selected = {'profile': self.selected_profile_indices, 'actor': self.selected_scene_actors,
                    'vertex': self.selected_vertices, 'edge': self.selected_edge_indices,
                    'face': self.selected_face_ids}
        return value in selected[kind]

    def select_context_sketch_geometry(self):
        if not self.scene_selection_enabled() or not self._prepare_sketch_selection():
            return None
        target = self._pick_history_selection(include_references=True, filtered=True, constraints=True)
        if target is None or target[0] == 'radius':
            return None
        if target[0] == 'reference':
            linked = self.history_link_actors.get(target[1])
            if linked is None:
                if (offset := self._associative_offset_at_actor(target[1])) is not None:
                    target = ('offset', offset)
                elif (corner := self._associative_corner_at_actor(target[1])) is not None:
                    target = ('corner', corner)
                elif (pattern := self._associative_pattern_at_actor(target[1])) is not None:
                    target = ('pattern', pattern)
                elif (mirror := self._associative_mirror_at_actor(target[1])) is not None:
                    target = ('mirror', mirror)
                else:
                    return None
            else:
                target = ('link', linked[0])
        if target not in self.history_selection_items or target[0] == 'offset':
            self.set_history_selection([target])
        return target

    def _associative_actor_name(self, actor):
        segment = self.history_segment_actors.get(actor)
        return (segment[1] if segment is not None and segment[0] < 0
                else self.history_mirror_point_actors.get(actor))

    def _associative_pattern_at_actor(self, actor):
        from UI.model.sketch_pattern import sketch_pattern_owner

        return sketch_pattern_owner(self._associative_actor_name(actor),
                                    self.history_edit_graph.results[self.history_edit_id],
                                    self.history_edit_graph, self.history_edit_id)

    def _associative_mirror_at_actor(self, actor):
        from UI.model.sketch_mirror import sketch_mirror_owner

        return sketch_mirror_owner(self._associative_actor_name(actor),
                                   self.history_edit_graph.results[self.history_edit_id],
                                   self.history_edit_graph, self.history_edit_id)

    def _associative_offset_at_actor(self, actor):
        from UI.model.sketch_offset import offset_curve_id
        segment = self.history_segment_actors.get(actor)
        if segment is None or segment[0] != -1:
            return None
        name = segment[1]
        identifier = offset_curve_id(name)
        if identifier is not None:
            sketch = self.history_edit_graph.results[self.history_edit_id]
            if any(key == name for key, _ in sketch.offset_edges):
                return identifier
        return None

    def _associative_corner_at_actor(self, actor):
        segment = self.history_segment_actors.get(actor)
        if segment is not None and segment[0] == -1 and isinstance(segment[1], str) and segment[1].startswith('corner:'):
            key = segment[1]
            sketch = self.history_edit_graph.results[self.history_edit_id]
            if any(name == key for name, _ in sketch.corner_edges):
                return key
        return None

    def preview_scene_face(self, index):
        self.clear_scene_hover(render=False)
        if index is not None:
            self.hover_actor = self._highlight_geometry(self._face_mesh({index}), HOVER_COLOR, opacity=.55)
        self.plotter.render()

    def preview_scene_target(self, target, *, through=False):
        self.clear_scene_hover(render=False)
        if target is not None:
            if target[0] == 'face' and not through:
                self.preview_scene_face(target[1])
                return
            self.hover_actor = self._draw_scene_hover(*target, force=through)
            if through and self.hover_actor is not None:
                # The candidate can be behind an opaque face. Show it as a
                # translucent preview, without modifying or repicking the solid.
                overlay = self._viewport_overlay_renderer()
                self.highlight_renderer.RemoveActor(self.hover_actor)
                overlay.AddActor(self.hover_actor)
                self._through_hover_renderer = overlay
                self.hover_actor.GetProperty().SetOpacity(.45)
        self.plotter.render()

    def obscured_faces(self, x, y):
        body = self.plotter.actors.get('main_part')
        if body is None or not body.GetVisibility() or self.current_part is None:
            return []
        renderer = self.plotter.renderer
        endpoints = []
        for depth in (0., 1.):
            renderer.SetDisplayPoint(x, y, depth)
            renderer.DisplayToWorld()
            point = renderer.GetWorldPoint()
            if abs(point[3]) < 1e-12:
                return []
            endpoints.append(np.asarray(point[:3]) / point[3])
        mesh = body.mapper.dataset
        if not isinstance(mesh, pv.PolyData):
            return []
        points, cells = mesh.ray_trace(*endpoints)
        face_ids = mesh.cell_data['face_id']
        ordered = sorted(zip(points, cells), key=lambda hit: np.linalg.norm(hit[0] - endpoints[0]))
        return list(dict.fromkeys(int(face_ids[cell]) for point, cell in ordered
                                  if self.section_obscures_pick is None
                                  or not self.section_obscures_pick(renderer, (x, y), point)))

    def _on_hover(self, *args):
        if self.interaction_locked and self.operation_scene_hover is not None:
            self.operation_scene_hover()
            return
        if self.sketch_editing and (spatial := getattr(self, 'inline_spatial_session', None)) is not None:
            spatial.hover()
            return
        if self._selecting_for_sketch_move() and self.sketch_modifier.hover_manipulators():
            self.clear_scene_hover()
            return
        if self.sketch_modifier is not None and not self._selecting_for_sketch_move():
            self.clear_scene_hover()
            if self.control_modifier_active() and not self._selecting_sketch_sources():
                self.sketch_modifier.clear_preview()
                self.sketch_modifier.preview_key = None
                if getattr(self.sketch_modifier, 'command', None) == 'constraint':
                    self.sketch_modifier.cursor_hint(False)
            else:
                self.sketch_modifier.hover()
            return
        sketch_target = False
        if self.selecting_sketch_plane and not self.interaction_locked:
            target, _ = self._pick_sketch_support()
            if target is not None and target[0] == 'face' and self._planar_sketch_face(target[1]) is None:
                target = None
            if target is not None and target[0] == 'surface_plane' and self.visible_planar_surface(target[1]) is None:
                target = None
        elif self.sketch_editing:
            if self.interaction_locked or self.history_drag_name is not None or (
                    self.active_tool is not None and self.active_tool.is_drawing):
                self.clear_scene_hover()
                return
            target = (self._pick_history_selection(include_references=True, by_segment=self.sketch_modifier is None,
                                                   filtered=True, constraints=self.sketch_modifier is None)
                      if self.scene_selection_enabled() and self._prepare_sketch_selection() else None)
            sketch_target = target is not None
            if target is None and self.sketch_modifier is None:
                target = self._pick_scene_target(hover=True)
        elif self.scene_selection_enabled():
            target = self._pick_scene_target(hover=True)
        else:
            self.clear_scene_hover()
            return
        if target is not None and target[0] == 'surface_plane':
            surface = self.visible_planar_surface(target[1])
            target = ('actor', surface.actor) if surface is not None else None
        if target == self.hover_target:
            return
        self.clear_scene_hover(render=False)
        self.hover_target = target
        if target is not None:
            self.hover_actor = (self._draw_history_hover(*target) if sketch_target
                                else self._draw_scene_hover(*target))
        self.plotter.render()

    def clear_scene_hover(self, render=True):
        target = self.hover_target
        badge_hover = target is not None and target[0] in ('constraint', 'offset', 'pattern')
        if badge_hover and target[0] == 'constraint':
            self._style_history_annotation(target[1], selected=target in self.history_selection_items)
        elif badge_hover and target[0] == 'offset':
            self.history_offset_badges.style_offset(target[1], selected=target in self.history_selection_items)
        elif badge_hover:
            self.history_pattern_badges.style_pattern(target[1], selected=target in self.history_selection_items)
        self.hover_target = None
        if self.hover_actor is not None:
            renderer = getattr(self, '_through_hover_renderer', None)
            (renderer if renderer is not None else self.highlight_renderer).RemoveActor(self.hover_actor)
            self._through_hover_renderer = None
            self.hover_actor = None
            badge_hover = True
        if render and badge_hover:
            self.plotter.render()

    def _draw_scene_hover(self, kind, value, *, force=False):
        if kind == 'component':
            if force or value not in self.project_selection.components:
                mesh = self.project_selection.component_mesh(value)
                if mesh is not None:
                    return self._highlight_geometry(mesh, HOVER_COLOR, opacity=.55)
        elif kind in ('face', 'body'):
            if force or value not in self.selected_face_ids:
                ids = self._solid_face_indices(value) if kind == 'body' else {value}
                return self._highlight_geometry(self._face_mesh(ids), HOVER_COLOR, opacity=.75)
        elif kind == 'edge':
            if force or value not in self.selected_edge_indices:
                return self._highlight_geometry(self._edge_mesh(value), HOVER_COLOR, width=4)
        elif kind == 'edge_chain':
            self._cache_body_topology()
            edges = [self._edge_mesh(index) for index in value if 0 <= index < len(self._body_edges)]
            if edges:
                return self._highlight_geometry(pv.merge(edges, merge_points=False), HOVER_COLOR, width=4)
        elif kind == 'vertex':
            if force or value not in self.selected_vertices:
                return self._highlight_geometry(pv.PolyData(np.asarray([value])), HOVER_COLOR, size=10)
        else:
            source = (self.plotter.actors[self.profiles[value]['name']] if kind == 'profile' else value)
            unselected_profile = kind != 'profile' or value not in self.selected_profile_indices
            if force or (unselected_profile and source not in self.selected_scene_actors):
                prop = source.GetProperty()
                actor = self._highlight_geometry(source.GetMapper().GetInput(), HOVER_COLOR,
                                                 opacity=min(.85, prop.GetOpacity() + .22),
                                                 width=prop.GetLineWidth() + 2, size=prop.GetPointSize() + 3)
                actor.SetUserMatrix(source.GetMatrix())
                return actor

    def _on_click(self, *args):
        if self.interaction_locked:
            if self.operation_scene_click is not None:
                self.operation_scene_click()
            return
        if self.selecting_sketch_plane:
            self._select_sketch_plane()
            return
        if self.sketch_editing:
            if (spatial := getattr(self, 'inline_spatial_session', None)) is not None:
                spatial.click()
                return
            if self.sketch_modifier is not None:
                if self._selecting_sketch_sources() or not self.control_modifier_active():
                    self.clear_scene_hover()
                    self.sketch_modifier.apply()
                return
            if self.scene_selection_enabled() and self._prepare_sketch_selection():
                self.active_tool = None
                toggle = self.control_modifier_active()
                self._begin_history_drag(extend=toggle or self.shift_modifier_active(), toggle=toggle)
            return
        if self.profile_selection_callback is not None:
            self._select_profile()
            return
        toggle = self.control_modifier_active()
        extend = toggle or self.shift_modifier_active()
        interactor = getattr(getattr(self.plotter, 'iren', None), 'interactor', None)
        whole_body = bool(interactor is not None and interactor.GetRepeatCount())
        target = self._pick_scene_target(whole_body=whole_body)
        if whole_body and target is not None and target[0] == 'face':
            target = ('body', target[1])
        if not (extend and not toggle and self.scene_target_selected(target)):
            self.select_scene_target(target, extend, whole_body)

    def select_scene_target(self, target, extend=False, whole_body=False):
        self.clear_scene_hover(render=False)
        if not extend:
            self.clear_scene_selection(render=False)
        if target is None:
            self.plotter.render()
            self.project_selection.changed()
            return
        kind, value = target
        if kind == 'profile':
            self._select_profile(picked_actor=self.plotter.actors[self.profiles[value]['name']], toggle=extend)
        elif kind == 'actor':
            self._toggle_scene_actor(value)
        elif kind == 'vertex':
            self._toggle_vertex(value)
        elif kind == 'edge':
            self._toggle_selected_edge(value)
        elif kind == 'component':
            if value in self.project_selection.component_index()[2]:
                self.project_selection.components.symmetric_difference_update({value})
                self.project_selection.refresh_component_highlights()
                self.plotter.render()
        else:
            face_ids = self._solid_face_indices(value) if whole_body or kind == 'body' else {value}
            if face_ids <= self.selected_face_ids:
                self.selected_face_ids.difference_update(face_ids)
            else:
                self.selected_face_ids.update(face_ids)
            self._highlight_selected_faces(value)
        self.project_selection.changed()

    def _cached_solid_topology(self):
        part = self.current_part
        if part is None:
            return None
        if self._selection_body_groups is None or self._selection_body_groups[0] is not part:
            solids = list(part.solids())
            topology = BodyTopology.from_part(part, solids)
            groups = [set() for _ in solids]
            for index, owner in enumerate(topology.owners):
                if owner >= 0:
                    groups[owner].add(index)
            # A shared face is never used to infer body ownership, but still
            # belongs to the highlight of each independently identified body.
            for index, owners in topology.shared.items():
                for owner in owners:
                    groups[owner].add(index)
            last_owner = topology.owners.copy()
            for index, owners in topology.shared.items():
                last_owner[index] = owners[-1]
            self._selection_body_groups = part, topology.owners, tuple(map(frozenset, groups)), last_owner
        return self._selection_body_groups

    def _solid_face_indices(self, face_index):
        topology = self._cached_solid_topology()
        if topology is None or type(face_index) is not int:
            return {face_index}
        _source, owners, groups, _last = topology
        if not 0 <= face_index < len(owners) or owners[face_index] < 0:
            return {face_index}
        return groups[owners[face_index]]

    def solid_body_face_ids(self, index):
        topology = self._cached_solid_topology()
        return topology[2][index] if topology is not None and 0 <= index < len(topology[2]) else frozenset()

    def canonical_body_subset(self, face_ids):
        mesh = self._canonical_body_mesh
        return self._face_cache.extract(mesh, face_ids) if mesh is not None else None

    def _face_mesh(self, face_ids, actor=None):
        actor = self.plotter.actors['main_part'] if actor is None else actor
        mesh = actor.mapper.dataset
        return self._face_cache.extract(mesh, face_ids)

    def _highlight_selected_faces(self, face_id=-1, render=True):
        self.selected_face_id = face_id if face_id in self.selected_face_ids else next(iter(self.selected_face_ids), -1)
        self._clear_highlight(render=False)
        if self.selected_face_ids:
            self.highlight_actor = self._highlight_geometry(self._face_mesh(self.selected_face_ids), self.selection_color)
        if render:
            self.plotter.render()

    def select_scene_rectangle(self, start, end, crossing, extend=False, subtract=False, polygon=None, *, toggle=False):
        if not self.scene_selection_enabled():
            return
        extend = extend or toggle
        window = (LassoWindow(self.plotter.renderer, polygon, crossing) if polygon is not None
                  else SelectionWindow(self.plotter.renderer, start, end, crossing))
        if self.sketch_editing:
            if self._prepare_sketch_selection():
                self._select_history_rectangle(window, extend or subtract, subtract=subtract, toggle=toggle)
            return
        if self.scene_priority == 'component':
            return self._select_component_region(window, start, end, extend, subtract, toggle)
        if not extend and not subtract:
            self.clear_scene_selection(render=False)
        else:
            self.clear_scene_hover(render=False)

        profiles, other = self._scene_actors()
        showable = None
        if not self.selection_through:
            from UI.model.visible_selection import visible_cells
            showable = visible_cells(self.plotter.renderer, start, end, self.plotter.actors.get('main_part'))

        def actor_matches(actor):
            return (actor.GetVisibility() and actor.GetPickable() and (showable is None or actor in showable)
                    and window.matches_actor(actor))

        def update_selection(collection, matches):
            if subtract:
                collection.difference_update(matches)
            elif toggle:
                collection.symmetric_difference_update(matches)
            else:
                collection.update(matches)

        for actor, index in profiles.items():
            if actor_matches(actor):
                if (subtract or toggle) and index in self.selected_profile_indices:
                    self.selected_profile_indices.remove(index)
                elif not subtract and index not in self.selected_profile_indices:
                    self.selected_profile_indices.append(index)
        self._refresh_profile_selection()
        for actor in other:
            if (toggle or (actor in self.selected_scene_actors) == subtract) and actor_matches(actor):
                self._toggle_scene_actor(actor, render=False)

        body = self.plotter.actors.get('main_part')
        if self.current_part is not None and body is not None and body.GetVisibility() and body.GetPickable():
            mesh = body.mapper.dataset
            face_ids = mesh.cell_data['face_id']
            visible_faces = set(np.unique(face_ids)) if showable is None else {face_ids[i] for i in showable.get(body, ())
                                                                          if 0 <= i < len(face_ids)}
            if 'body' in self.scene_filters or self.scene_priority == 'body':
                # Keep the existing area-select policy for multiply owned
                # faces, but vectorize lookup over the displayed triangles.
                _part, _unique, _grouped, last_owner = self._cached_solid_topology()
                cell_faces = np.asarray(face_ids, dtype=np.intp)
                groups = last_owner[cell_faces]
                visible_groups = set(last_owner[list(visible_faces)])
                matches = (window.matching_groups(mesh, groups) & visible_groups) - {-1}
                update_selection(self.selected_face_ids, set(map(int, np.flatnonzero(np.isin(last_owner, list(matches))))))
            elif 'face' in self.scene_filters and self.scene_priority in ('auto', 'face'):
                update_selection(self.selected_face_ids, window.matching_groups(mesh, face_ids) & visible_faces)
            pick_edges = 'edge' in self.scene_filters and self.scene_priority in ('auto', 'edge')
            pick_vertices = 'vertex' in self.scene_filters and self.scene_priority in ('auto', 'vertex')
            if pick_edges or pick_vertices:
                geometry = [self._body_face_geometry(int(index)) for index in visible_faces]
                if pick_edges:
                    edges = sorted({edge for face_edges, _ in geometry for edge in face_edges})
                    update_selection(self.selected_edge_indices, self._edges_in_window(window, edges))
                if pick_vertices:
                    vertices = sorted({point for _, face_points in geometry for point in face_points})
                    if vertices:
                        for point, inside in zip(vertices, window.points_inside(np.asarray(vertices))):
                            if inside and (toggle or (point in self.selected_vertices) == subtract):
                                self._toggle_vertex(point, render=False)
            self._highlight_selected_faces(self.selected_face_id, render=False)
            self.redraw_selected_edges(render=False)
        self.plotter.render()
        self.project_selection.changed()

    def _select_component_region(self, window, start, end, extend, subtract, toggle):
        self.clear_scene_hover(render=False)
        if not extend and not subtract:
            self.clear_scene_selection(render=False)
        body = self.plotter.actors.get('main_part')
        hits = set()
        if body is not None and body.GetVisibility() and body.GetPickable():
            mesh = body.mapper.dataset
            if 'face_id' in mesh.cell_data:
                faces = np.asarray(mesh.cell_data['face_id'], dtype=np.intp)
                groups, ids = self.project_selection.component_cell_groups(faces)
                if groups is not None:
                    hits = window.matching_groups(mesh, groups) - {-1}
                    if not self.selection_through:
                        from UI.model.visible_selection import visible_cells
                        pixels = visible_cells(self.plotter.renderer, start, end, body).get(body, ())
                        hits &= {int(groups[i]) for i in pixels if 0 <= i < len(groups)}
                    hits = {ids[i] for i in hits}
        selected = self.project_selection.components
        if subtract:
            selected.difference_update(hits)
        elif toggle:
            selected.symmetric_difference_update(hits)
        else:
            selected.update(hits)
        self.project_selection.refresh_component_highlights()
        self.plotter.render()
        self.project_selection.changed()

    def pick_scene_paint_targets(self, samples):
        """Pick filtered targets without committing a selection."""
        if not self.scene_selection_enabled():
            return
        sketch = self.sketch_editing
        if sketch and not self._prepare_sketch_selection():
            return
        interactor = self.plotter.iren.interactor
        previous = interactor.GetEventPosition()
        picked = {}
        try:
            for x, y in dict.fromkeys((round(x), round(y)) for x, y in samples):
                interactor.SetEventPosition(x, y)
                if sketch:
                    target = self._pick_history_selection(named_only=True, include_references=True,
                                                          by_segment=not self._selecting_sketch_sources(), filtered=True)
                    if target and target[0] == 'reference':
                        link = self.history_link_actors.get(target[1])
                        target = ('link', link[0]) if link else None
                else:
                    target = self._pick_scene_target()
                if target is not None:
                    picked[target] = None
        finally:
            interactor.SetEventPosition(*previous)

        return picked

    def preview_scene_paint_targets(self, targets):
        """Append non-pickable overlays for targets newly reached by the brush."""
        actors = []
        faces = set()
        for kind, value in targets:
            if self.sketch_editing:
                actor = self._draw_history_hover(kind, value, force=True)
            elif kind in ('face', 'body'):
                faces.update(self._solid_face_indices(value) if kind == 'body' else {value})
                continue
            else:
                actor = self._draw_scene_hover(kind, value, force=True)
            if actor is not None:
                actors.append(actor)
        faces.difference_update(self.paint_preview_faces)
        if faces:
            actors.append(self._highlight_geometry(self._face_mesh(faces), HOVER_COLOR, opacity=.75))
            self.paint_preview_faces.update(faces)
        if actors:
            self.paint_preview_actors.extend(actors)
            self.plotter.render()

    def clear_scene_paint_preview(self, *, render=True):
        if self.paint_preview_actors:
            for actor in self.paint_preview_actors:
                self.highlight_renderer.RemoveActor(actor)
            self.paint_preview_actors.clear()
            if render:
                self.plotter.render()
        self.paint_preview_faces.clear()

    def select_scene_paint_targets(self, targets, extend=False, *, toggle=False):
        if not self.scene_selection_enabled():
            return
        picked = dict.fromkeys(targets)
        if self.sketch_editing:
            if self.history_edit_id is not None:
                self._apply_history_selection_hits(picked, extend or toggle, toggle=toggle)
            return
        if self.scene_priority == 'component':
            picked = {key: None for key in picked if key[0] == 'component'}
        self._apply_design_target_selection(picked, extend, toggle=toggle)

    def select_design_targets(self, targets):
        # A tool with an explicit target kind supersedes the click priority,
        # but not a modal tool's lock or an active sketch editing session.
        if self.sketch_editing or not self.scene_selection_enabled():
            return
        self._apply_design_target_selection(dict.fromkeys(targets), False, toggle=False)

    def _apply_design_target_selection(self, picked, extend, *, toggle):
        if not (extend or toggle):
            self.clear_scene_selection(render=False)
        else:
            self.clear_scene_hover(render=False)
        face_hits = set()
        for kind, value in picked:
            if kind == 'profile':
                if value in self.selected_profile_indices and toggle:
                    self.selected_profile_indices.remove(value)
                elif value not in self.selected_profile_indices:
                    self.selected_profile_indices.append(value)
            elif kind == 'actor':
                if toggle or value not in self.selected_scene_actors:
                    self._toggle_scene_actor(value, render=False)
            elif kind == 'vertex':
                if toggle or value not in self.selected_vertices:
                    self._toggle_vertex(value, render=False)
            elif kind == 'edge':
                if toggle and value in self.selected_edge_indices:
                    self.selected_edge_indices.remove(value)
                else:
                    self.selected_edge_indices.add(value)
            elif kind == 'body':
                face_hits.update(self._solid_face_indices(value))
            elif kind == 'component':
                if value in self.project_selection.component_index()[2]:
                    if toggle:
                        self.project_selection.components.symmetric_difference_update({value})
                    else:
                        self.project_selection.components.add(value)
            else:
                face_hits.add(value)
        if toggle:
            self.selected_face_ids.symmetric_difference_update(face_hits)
        else:
            self.selected_face_ids.update(face_hits)
        self.project_selection.refresh_component_highlights()
        self._refresh_profile_selection()
        self._highlight_selected_faces(self.selected_face_id, render=False)
        self.redraw_selected_edges(render=False)
        self.plotter.render()
        self.project_selection.changed()

    def _edges_in_window(self, window, edges):
        if not edges:
            return set()
        lines = [self._edge_points(index) for index in edges]
        counts = np.asarray([len(line) for line in lines])
        starts = np.delete(np.arange(counts.sum() - 1), np.cumsum(counts)[:-1] - 1)
        cells = np.column_stack((np.full(len(starts), 2), starts, starts + 1))
        mesh = pv.PolyData(np.concatenate(lines), lines=cells.ravel())
        return window.matching_groups(mesh, np.repeat(edges, counts - 1))

    def _toggle_scene_actor(self, actor, render=True):
        prop = actor.GetProperty()
        if actor in self.selected_scene_actors:
            prop.SetColor(*self.selected_scene_actors.pop(actor))
        else:
            self.selected_scene_actors[actor] = prop.GetColor()
            prop.SetColor(*pv.Color(self.selection_color).float_rgb)
        if render:
            self.plotter.render()

    def _toggle_vertex(self, point, render=True):
        actor = self.selected_vertices.pop(point, None)
        if actor is None:
            self.selected_vertices[point] = self._highlight_geometry(
                pv.PolyData(np.asarray([point])), self.selection_color, size=12)
        else:
            self.highlight_renderer.RemoveActor(actor)
        if render:
            self.plotter.render()

    def _vertex_on_face(self, face_index, *, tolerance=8.):
        renderer = self.plotter.renderer
        cursor = self.plotter.iren.get_event_position()
        nearest, best = None, tolerance ** 2
        for point in self._body_face_geometry(face_index)[1]:
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            distance = (x - cursor[0]) ** 2 + (y - cursor[1]) ** 2
            if distance < best:
                nearest, best = point, distance
        return nearest

    def shared_selection_geometry(self):
        """Stable non-pickable highlights for inactive model views.

        The pointer hover and in-progress paint preview belong to the active
        interaction only. Persistent selection is a property of the document.
        """
        actors = [('face', self.highlight_actor)]
        actors.extend((('edge', index), value) for index, value in enumerate(self.edge_selection_actors))
        actors.extend((('vertex', key), value) for key, value in self.selected_vertices.items())
        actors.extend((('outline', key), value) for key, value in self.project_selection.outlines.items())
        return {('selection', key): actor for key, actor in actors if actor is not None}

    def clear_scene_selection(self, render=True):
        self.project_selection.clear()
        for actor, color in self.selected_scene_actors.items():
            actor.GetProperty().SetColor(*color)
        self.selected_scene_actors.clear()
        refresh_profiles = bool(self.selected_profile_indices)
        self.selected_profile_indices.clear()
        self.selected_profile_index = None
        if refresh_profiles:
            self._refresh_profile_selection()
        self.clear_body_selection(render=render)
        if render:
            self.project_selection.changed()

    def clear_body_selection(self, render=True):
        self.project_selection.clear_body_intent()
        self.clear_scene_hover(render=False)
        self.selected_face_id = -1
        self.selected_face_ids.clear()
        for actor in self.selected_vertices.values():
            self.highlight_renderer.RemoveActor(actor)
        self.selected_vertices.clear()
        self._clear_highlight(render=False)
        self.clear_selected_edges(render=render)

    def show_timeline_geometry(self, feature_ids=(), *, render=True):
        """Highlight produced faces of live Timeline rows without selecting the scene."""
        graph = self.parametric_graph
        identities = frozenset(feature_ids)
        if (not identities or graph is None
                or self.interaction_locked or self.sketch_editing or self.pending_sketch
                or self.selecting_sketch_plane or self.profile_selection_callback is not None
                or graph.latest_solid is not self.current_part):
            changed = self.clear_timeline_geometry()
        else:
            source = self._timeline_geometry_source
            if source is None or source[0] is not graph or source[1] != identities:
                from UI.model.timeline_geometry import timeline_face_ids

                source = graph, identities, timeline_face_ids(graph, identities)
                self._timeline_geometry_source = source
            changed = self.sync_timeline_geometry_visibility()
        if changed and render:
            self.plotter.render()

    def sync_timeline_geometry_visibility(self, actor=None):
        source = self._timeline_geometry_source
        if source is None:
            return False
        if (source[0] is not self.parametric_graph or self.interaction_locked or self.sketch_editing
                or self.pending_sketch or self.selecting_sketch_plane or self.profile_selection_callback is not None):
            return self.clear_timeline_geometry()
        if actor is None:
            actor = self.plotter.actors.get('main_part')
        mesh = actor.mapper.dataset if actor is not None and actor.GetVisibility() else None
        visible = self._face_cache.present_faces(mesh) if mesh is not None else frozenset()
        faces = source[2].intersection(visible)
        from UI.model.timeline_curve_overlay import combined_sketch_curves, visible_sketch_sources

        curves = visible_sketch_sources(self, source[1])
        display_key = mesh.GetMeshMTime() if mesh is not None else None, faces, tuple(row[2] for row in curves)
        old = self._timeline_geometry_display
        if old is not None and old[0] is mesh and old[1] == display_key:
            return False
        changed = self._remove_timeline_geometry_actor()
        self._timeline_geometry_display = mesh, display_key
        if faces:
            overlay = self._face_cache.extract(mesh, faces)
            if overlay.n_cells:
                # Large extrusions can cover the entire part. Keep the underlying
                # lighting visible even when the user explicitly selects a step.
                self.timeline_geometry_actor = self._highlight_geometry(overlay, '#69b4ed', opacity=.32)
                # The section tool adds/removes its plane on this exact collection.
                # Sharing it keeps the highlight clipped without guessing at caps
                # or sending any selection event to the section editor.
                mapper = actor.GetMapper()
                planes = mapper.GetClippingPlanes()
                if planes is None:
                    planes = vtk.vtkPlaneCollection()
                    mapper.SetClippingPlanes(planes)
                self.timeline_geometry_actor.GetMapper().SetClippingPlanes(planes)
                changed = True
        if (lines := combined_sketch_curves(curves)) is not None:
            self.timeline_curve_actor = self._highlight_geometry(lines, HOVER_COLOR, width=4)
            changed = True
        return changed

    def _remove_timeline_geometry_actor(self):
        actors = tuple(actor for actor in (self.timeline_geometry_actor, self.timeline_curve_actor) if actor is not None)
        for actor in actors:
            self.highlight_renderer.RemoveActor(actor)
        self.timeline_geometry_actor = self.timeline_curve_actor = None
        return bool(actors)

    def clear_timeline_geometry(self):
        self._timeline_geometry_source = None
        self._timeline_geometry_display = None
        return self._remove_timeline_geometry_actor()

    def retain_visible_body_selection(self, actor):
        """Body visibility changes the rendered cells, not the canonical topology."""
        self.sync_timeline_geometry_visibility(actor)
        self.clear_scene_hover(render=False)
        self.project_selection.refresh_component_highlights()
        if not (self.selected_face_ids or self.selected_edge_indices or self.selected_vertices):
            return
        if not actor.GetVisibility():
            self.clear_body_selection(render=False)
            return
        faces = self._face_cache.present_faces(actor.mapper.dataset)
        if not faces:
            self.clear_body_selection(render=False)
            return
        self.selected_face_ids.intersection_update(faces)
        self._highlight_selected_faces(self.selected_face_id, render=False)
        missing_edges = self.selected_edge_indices.copy()
        missing_points = set(self.selected_vertices)
        for face_id in faces:
            if not (missing_edges or missing_points):
                break
            edges, points = self._body_face_geometry(face_id)
            missing_edges.difference_update(edges)
            missing_points.difference_update(points)
        if missing_edges:
            self.selected_edge_indices.difference_update(missing_edges)
            self.redraw_selected_edges(render=False)
        for point in missing_points:
            self._toggle_vertex(point, render=False)

    def selected_body_index(self):
        if self.current_part is None:
            return None
        return body_index_for_face(self.current_part, self.selected_face_id)

    def delete_selected_body(self):
        if self.pending_sketch or self.sketch_editing or self.selecting_sketch_plane:
            raise ValueError("Finish the current sketch and solid operation first.")
        index = self.selected_body_index()
        if index is None:
            raise ValueError("Select a body by clicking one of its faces.")
        self.delete_snapshot_body(index)

    def delete_snapshot_body(self, index):
        previous = self.current_part
        solids = list(previous.solids())
        if not 0 <= index < len(solids):
            raise ValueError('The body no longer exists.')
        remaining = solids[:index] + solids[index + 1:]
        if remaining:
            self.commit_result(cad_core.Part(remaining), "Delete body", {"Body index": index + 1})
        else:
            self._restore_result(None)
            self.undo_stack.append(previous)
            self.redo_stack.clear()
            self.legacy_migration_redo = None
            self.timeline.append("Delete body", {"Body index": index + 1})
            self.timeline_callback()
        self.status_callback("Selected body deleted. Use Undo to restore it.")

    def clear_selected_edges(self, render=True):
        for actor in self.edge_selection_actors:
            self.highlight_renderer.RemoveActor(actor)
        self.edge_selection_actors = []
        self.selected_edge_indices.clear()
        if render and self.plotter is not None:
            self.plotter.render()

    def _edge_at_cursor(self, straight_only=False):
        face_index, _ = self._get_face_under_mouse()
        if face_index < 0 or self.current_part is None:
            return None
        return self._edge_on_face(face_index, straight_only)

    def _edge_on_face(self, face_index, straight_only=False, tolerance=12., *, geometry=None, eligible=None,
                      allow_face=False):
        candidates, _ = self._body_face_geometry(face_index)
        renderer = self.plotter.renderer
        self._screen_edges.prepare(renderer, self.current_part)
        kind = cad_core.GeomType.LINE if straight_only else geometry
        lines = ((index, self._screen_edges.project(renderer, index, self._edge_points(index))) for index in candidates
                 if (kind is None or self._body_edges[index].geom_type == kind)
                 and (eligible is None or eligible(self._body_edges[index])))
        return nearest_screen_polyline(lines, self.plotter.iren.get_event_position(), tolerance, allow_face=allow_face)

    def _cache_body_topology(self):
        if self._pick_part is not self.current_part:
            self._pick_part = self.current_part
            self._body_faces = list(self.current_part.faces())
            self._body_edges = list(self.current_part.edges())
            self._edge_ids = {edge: index for index, edge in enumerate(self._body_edges)}
            self._face_geometry = {}
            self._edge_samples = {}

    def _body_face_geometry(self, face_index):
        self._cache_body_topology()
        if face_index not in self._face_geometry:
            face = self._body_faces[face_index]
            self._face_geometry[face_index] = (
                tuple(self._edge_ids[edge] for edge in face.edges() if edge in self._edge_ids),
                tuple(tuple(vertex.center()) for vertex in face.vertices()),
            )
        return self._face_geometry[face_index]

    def _edge_points(self, index):
        if index not in self._edge_samples:
            edge = self._body_edges[index]
            count = 2 if edge.geom_type == cad_core.GeomType.LINE else max(65, min(257, int(edge.length * 8) + 2))
            self._edge_samples[index] = np.asarray([tuple(edge.position_at(t)) for t in np.linspace(0, 1, count)])
        return self._edge_samples[index]

    def _edge_mesh(self, index):
        return pv.lines_from_points(self._edge_points(index))

    def _nearest_edge(self, edges, candidates, samples=65, tolerance=12.):
        if not candidates:
            return None
        renderer = self.plotter.renderer
        def project(point):
            renderer.SetWorldPoint(float(point[0]), float(point[1]), float(point[2]), 1.0)
            renderer.WorldToDisplay()
            return renderer.GetDisplayPoint()
        return nearest_screen_edge(edges, candidates, self.plotter.iren.get_event_position(), project,
                                   tolerance=tolerance, samples=samples)

    def select_edge_at_cursor(self):
        index = self._edge_at_cursor()
        if index is None:
            self.status_callback("Click closer to an edge.")
            return
        self._toggle_selected_edge(index)
        self.project_selection.changed()

    def _toggle_selected_edge(self, index):
        if index in self.selected_edge_indices:
            self.selected_edge_indices.remove(index)
        else:
            self.selected_edge_indices.add(index)
        self.redraw_selected_edges()
        self.status_callback(f"Selected edges: {len(self.selected_edge_indices)}. Ctrl-click to change the selection.")

    def redraw_selected_edges(self, render=True):
        for actor in self.edge_selection_actors:
            self.highlight_renderer.RemoveActor(actor)
        self.edge_selection_actors = []
        if self.current_part is not None and self.selected_edge_indices:
            self._cache_body_topology()
            for index in sorted(self.selected_edge_indices):
                if 0 <= index < len(self._body_edges):
                    actor = self._highlight_geometry(self._edge_mesh(index), self.selection_color, width=5)
                    self.edge_selection_actors.append(actor)
        if render:
            self.plotter.render()

    def _highlight_geometry(self, mesh, color, opacity=1., width=1., size=1.):
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputData(mesh)
        mapper.ScalarVisibilityOff()
        # The slope term keeps the highlight in front of its own triangles
        # at oblique angles while preserving occlusion by the solid.
        mapper.SetResolveCoincidentTopologyToPolygonOffset()
        mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-1, -8)
        mapper.SetRelativeCoincidentTopologyLineOffsetParameters(0, -16)
        mapper.SetRelativeCoincidentTopologyPointOffsetParameter(-24)

        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        actor.PickableOff()
        actor.UseBoundsOff()
        prop = actor.GetProperty()
        prop.SetColor(*pv.Color(color).float_rgb)
        prop.SetOpacity(opacity)
        prop.SetLighting(False)
        prop.SetLineWidth(width)
        prop.SetPointSize(size)
        self.highlight_renderer.AddActor(actor)
        return actor

    def _clear_highlight(self, render=True):
        if self.highlight_actor:
            self.highlight_renderer.RemoveActor(self.highlight_actor)
            self.highlight_actor = None
        if render:
            self.plotter.render()
    
    def exit_sketch_mode(self):
        if not self.sketch_editing:
            return
        if self.history_edit_id is not None:
            self.finish_history_sketch()
            return
        self.sketch_link_preselection.clear()
        graph = None
        sketch_feature = None
        if self.parametric_graph is not None or self.current_part is None:
            from UI.model.sketch_capture import capture_sketch
            definition = capture_sketch(self.get_current_sketch_data(), self.active_center, self.u_axis, self.v_axis)
            previous = self.parametric_graph
            plane = self._pending_sketch_plane(previous)
            from UI.model.component_sketch_scope import sketch_scope_for

            definition.update(sketch_scope_for(previous, self.active_component_occurrence))
            sketch_feature = Feature.create('Sketch', 'planar_sketch', definition, plane.id)
            graph = FeatureGraph([*(previous.features if previous else []), plane, sketch_feature],
                                 previous.parameters if previous else {}, previous=previous)
        self.plotter.remove_actor("sketch_grid")
        if self.constraint_glyph_actor is not None:
            self.plotter.remove_actor(self.constraint_glyph_actor)
            self.constraint_glyph_actor = None
        self.plotter.disable_picking()
        for tool in self.get_current_sketch_data()["sketch_func"]:
            tool.is_drawing = False
        self.sketch_plane_support = self.sketch_plane_surface_witness = None
        self.sketch_editing = False
        if graph is not None:
            self.install_parametric_graph(graph, component_sketch=sketch_feature.id)
            self.parametric_sketch_id = sketch_feature.id
            self.show_parametric_profiles(sketch_feature.id)
        else:
            self.parametric_sketch_id = None
            self.create_profile_mesh()

    def insert_origin_sketch(self, step, origin, *, displayed=None):
        graph = self.parametric_graph
        if graph is None or origin not in ORIGIN_NORMALS:
            raise ValueError('Choose a model history marker and an origin plane.')
        plane = Feature.create('Sketch plane', 'datum_plane', origin_support_parameters(origin))
        self._insert_history_sketch(step, plane, displayed=displayed)

    def _historical_sketch_face(self, step, index):
        graph = self.parametric_graph
        if graph is None:
            return None
        solid_id = graph.solid_id_at(step)
        solid = graph.results.get(solid_id)
        if solid is None:
            return None
        faces = solid.faces()
        if not 0 <= index < len(faces) or faces[index].geom_type != cad_core.GeomType.PLANE:
            return None
        return solid_id, solid

    def is_historical_planar_face(self, step, index):
        return self._historical_sketch_face(step, index) is not None

    def insert_face_sketch(self, step, index, point=None):
        target = self._historical_sketch_face(step, index)
        if target is None:
            raise ValueError('Choose a planar face on the rolled-back body.')
        solid_id, solid = target
        graph = self.parametric_graph
        reference = make_reference(solid_id, solid, 'face', index, graph.body_names.get(solid_id), anchor=point)
        plane = Feature.create('Sketch plane', 'datum_plane', {'face': reference}, solid_id)
        self._insert_history_sketch(step, plane)

    def _insert_history_sketch(self, step, plane, *, displayed=None):
        graph = self.parametric_graph
        sketch = Feature.create('Sketch', 'planar_sketch', {'entities': []}, plane.id)
        candidate = graph.inserting(step, (plane, sketch))
        projected = self._auto_project_face_sketch(candidate, sketch.id)
        notice = 'Reference face edges projected into the new sketch.'
        source_id = graph.solid_id_at(step)
        if (not projected and displayed is not None and self.auto_project_coplanar_geometry
                and 'face' not in plane.parameters and source_id is not None and displayed[0] == source_id
                and displayed[1]):
            from UI.model.sketch_automatic_projection import project_coplanar_face_edges

            projected = project_coplanar_face_edges(candidate, sketch.id, source_id, displayed[1])
            notice = 'Visible coplanar face edges projected into the new sketch.'
        self.start_history_sketch(sketch.id, draft_graph=projected or candidate, is_new=True,
                                  reference_solid=graph.results.get(source_id))
        self._insert_sketch_step = step
        if projected:
            self.status_callback(notice)

    def _auto_project_face_sketch(self, candidate, sketch_id):
        if not self.auto_project_reference_edges:
            return False
        from UI.model.sketch_automatic_projection import project_reference_face_edges

        sketch = candidate.feature_step(sketch_id)
        if sketch is None:
            return False
        plane = candidate.feature_step(sketch.input_id)
        return project_reference_face_edges(candidate, sketch_id, plane) if plane is not None else False

    def start_history_sketch(self, feature_id, *, draft_graph=None, is_new=False, reference_solid=None):
        if self.sketch_editing or self.pending_sketch or self.selecting_sketch_plane:
            raise ValueError('Finish or cancel the current sketch first.')
        if self.parametric_graph is None and draft_graph is None:
            raise ValueError('Open a parametric model first.')
        candidate = draft_graph if draft_graph is not None else FeatureGraph.from_data(
            self.parametric_graph.to_data(), previous=self.parametric_graph)
        feature = next((item for item in candidate.features if item.id == feature_id), None)
        sketch = candidate.results.get(feature_id)
        if feature is None or feature.kind != 'planar_sketch' or sketch is None:
            raise ValueError('Choose an active parametric sketch.')
        if self.active_component_occurrence is not None:
            from UI.model.component_sketch_scope import read_sketch_scope, sketch_scope_for

            allowed = sketch_scope_for(self.parametric_graph, self.active_component_occurrence)
            if read_sketch_scope(feature.parameters) != read_sketch_scope(allowed):
                raise ValueError('Activate the owning component to edit this sketch.')
        self.sketch_link_preselection = self._capture_sketch_link_selection(before=feature_id)
        self.clear_scene_selection(render=False)
        self._clear_sketch_spatial_actors()
        for profile in self.profiles:
            self.plotter.remove_actor(profile['name'])
        self.profiles = []
        self.selected_profile_index = None
        self.selected_profile_indices.clear()
        for actor in self.sketch_edge_actors:
            self.plotter.remove_actor(actor, render=False)
        self.sketch_edge_actors = []
        for previous_sketch in self.sketchs_data.values():
            for tool in previous_sketch['sketch_func']:
                for actor in tool.render_obj['points']:
                    self.plotter.remove_actor(actor, render=False)
        self.history_edit_id, self.history_edit_graph = feature_id, candidate
        self._constraint_changes.clear()
        self._constraint_redos.clear()
        self.history_selection = None
        self.history_origin_is_new = is_new
        self.active_center = np.asarray(tuple(sketch.plane.origin), dtype=float)
        self.active_normal = np.asarray(tuple(sketch.plane.z_dir), dtype=float)
        self.u_axis = np.asarray(tuple(sketch.plane.x_dir), dtype=float)
        self.v_axis = np.asarray(tuple(sketch.plane.y_dir), dtype=float)
        self.activated_sketch_id = max(self.sketchs_data.keys(), default=0) + 1
        self.sketchs_data[self.activated_sketch_id] = {'sketch_func':[], 'sketch_profiles':[], 'sketch_points':[],
                                                        'sketch_render_obj':{'points':[], 'lines':[]}}
        self.sketch_editing = True
        self.pending_sketch = True
        self.active_tool = None
        body = self.plotter.actors.get('main_part')
        if body is not None:
            self._sketch_hidden_body = body, body.GetVisibility()
            body.SetVisibility(False)
        try:
            if reference_solid is not None:
                self._insert_sketch_body = self.plotter.add_mesh(
                    b123d_to_pro_mesh(reference_solid), name='history_sketch_reference',
                    color='#9aa9b9', opacity=.35, pickable=False, reset_camera=False, render=False)
            # The solid is hidden. Fit the actual curves before sizing the
            # grid, otherwise VTK may frame only the little world axes.
            self.render_history_sketch(render=False)
            if self.auto_look_at_sketch:
                self.align_camera_to_normal(self.active_normal, render=False)
            self.update_grid_lod(render=False)
            self.refresh_camera_clipping()
            self.plotter.render()
        except Exception:
            self.cancel_history_sketch()
            raise
        self.status_callback('Drag sketch points, add geometry, then finish. Esc cancels when no tool is active.')

    def rename_parametric_feature(self, feature_id, name):
        graph = self.parametric_graph
        document = self.marker_edit.graph if self.marker_edit else graph
        previous = document.to_data()
        graph.edit(feature_id, name=name)
        if document is not graph:
            document.edit(feature_id, name=name)
        if previous != document.to_data():
            self.graph_undo.append(previous)
            self.graph_redo.clear()
            self.datum_plane_labels.rename(feature_id, name)
            self.timeline_callback()

    def _pending_sketch_plane(self, previous):
        from UI.model.component_datum_scope import datum_scope_for
        from UI.model.surface_construction_axis import SURFACE_SKETCH_PLANE

        support = None
        args = {'origin': self.active_center.tolist(), 'normal': self.active_normal.tolist(), 'x_dir': self.u_axis.tolist()}
        if self.sketch_plane_support:
            support, reference = self.sketch_plane_support
            if (witness := getattr(self, 'sketch_plane_surface_witness', None)) is not None:
                if previous is None or previous.results.get(support) is not witness:
                    raise ValueError('The sketch support surface changed. Start the sketch on the updated face.')
                args = {'method': SURFACE_SKETCH_PLANE, 'references': [reference]}
            else:
                args['face'] = reference
        args.update(datum_scope_for(previous, self.active_component_occurrence))
        return Feature.create('Sketch plane', 'datum_plane', args, support)

    def new_sketch_candidate(self, *, allow_empty=False):
        from UI.model.sketch_capture import capture_sketch
        sketch_data = self.get_current_sketch_data()
        definition = capture_sketch(sketch_data, self.active_center, self.u_axis, self.v_axis)
        if not definition['points'] and not allow_empty:
            raise ValueError('Draw sketch geometry before using this command.')
        previous = self.parametric_graph
        plane = self._pending_sketch_plane(previous)
        from UI.model.component_sketch_scope import sketch_scope_for

        definition.update(sketch_scope_for(previous, self.active_component_occurrence))
        feature = Feature.create('Sketch','planar_sketch',definition,plane.id)
        candidate = FeatureGraph([*(previous.features if previous else []), plane, feature],
                                 previous.parameters if previous else {}, previous=previous)
        return candidate, feature.id

    def recoverable_sketch(self):
        if not self.sketch_editing or self.parametric_graph is None and self.current_part is not None:
            return None
        if self.history_edit_id is not None:
            graph = self.merged_history_graph()
            sketch_id, is_new = self.history_edit_id, self.history_origin_is_new
        else:
            graph, sketch_id = self.new_sketch_candidate(allow_empty=True)
            is_new = True
        if self.marker_edit is not None:
            from UI.model.history_replay import replay_after_edit
            graph = replay_after_edit(self.marker_edit.graph, self.marker_edit.step, graph)
        return {'graph': graph.to_data(), 'sketch_id': sketch_id, 'is_new': is_new}

    def promote_current_sketch(self, allow_empty=False, *, draft=None):
        if not self.sketch_editing or self.history_edit_id is not None:
            raise ValueError('Start a new sketch first.')
        if self.parametric_graph is None and self.current_part is not None:
            raise ValueError('Convert the legacy model to parametric before using this command.')
        candidate, feature_id = draft if draft is not None else self.new_sketch_candidate(allow_empty=allow_empty)
        sketch_data = self.get_current_sketch_data()
        self.history_edit_id, self.history_edit_graph = feature_id, candidate
        self.history_selection = None
        self.history_origin_is_new = True
        try:
            self.render_history_sketch()
            self._record_drawings(sketch_data, candidate, first=True)
        except Exception:
            self.clear_history_sketch_actors()
            self.history_edit_id = self.history_edit_graph = None
            self.history_origin_is_new = False
            raise
        for actor in self.sketch_edge_actors: self.plotter.remove_actor(actor, render=False)
        self.sketch_edge_actors = []
        for tool in sketch_data['sketch_func']:
            for actor in tool.render_obj['points']: self.plotter.remove_actor(actor, render=False)
        sketch_data['sketch_func'] = []
        sketch_data.pop('constraints', None)
        sketch_data.pop('constraint_known_points', None)
        if self.constraint_glyph_actor is not None:
            self.plotter.remove_actor(self.constraint_glyph_actor, render=False)
            self.constraint_glyph_actor = None
        # A new sketch is last in history: its supporting solid is still valid.
        self.plotter.render()

    def clear_history_sketch_actors(self):
        self.cancel_history_drag(render=False)
        if self.history_dimension_drag is not None:
            self.history_dimension_drag.cancel(render=False)
        self.clear_scene_hover(render=False)
        if self.history_dimension_projection is not None:
            self.history_dimension_projection.close()
            self.history_dimension_projection = None
        for actor in self.history_edit_actors:
            self.plotter.remove_actor(actor, render=False)
        self.history_edit_actors = []
        self.history_spline_frames = {}
        self.history_point_actors = {}
        self.history_reference_points = []
        self.history_link_actors = {}
        self.history_mirror_point_actors = {}
        self.history_entity_actors = {}
        self.history_text_entities = set()
        self.history_segment_actors = {}
        self.history_dimension_labels = {}
        self.history_dimension_lines = {}
        self.history_dimension_text = {}
        self.history_constraint_labels = {}
        self.history_constraint_sources = {}
        self.history_fixed_curves = set()
        self.history_solved_curves = set()
        self.history_free_curves = set()
        self.history_constraint_badges.close()
        self.history_offset_badges.close()
        self.history_pattern_badges.close()

    def _prepare_named_sketch(self):
        if not self.sketch_editing:
            raise ValueError('Select a sketch plane first.')
        if self.history_edit_id is None:
            self.promote_current_sketch()
        else:
            self.flush_history_tools()

    def select_slot_centerline(self,index,*,expected_graph=None,expected_sketch=None):
        from UI.model.sketch_slot_centerline import ensure_slot_centerline
        if not self.sketch_editing or self.sketch_modifier is not None or self.active_tool is not None:
            raise ValueError('Finish the active sketch tool before selecting a slot centerline.')
        if expected_graph is not None and (self.history_edit_graph is not expected_graph or
                                           self.history_edit_id!=expected_sketch):
            raise ValueError('The selected sketch has changed. Select the slot again.')
        self._prepare_named_sketch()
        candidate,indices=ensure_slot_centerline(self.history_edit_graph,self.history_edit_id,index)
        self.history_edit_graph=candidate
        self.sketch_display['construction']=True
        self.history_selection_items=[('entity',i) for i in indices]
        self.history_selected_segments=[]
        self.render_history_sketch()
        self.status_callback('Slot centerline selected. Constrain its direction or edit the shared path points.')
        return indices

    def start_sketch_constraint(self, mode, *, russian=False):
        from UI.model.sketch_constraint_session import SketchConstraintSession
        if (self.interaction_locked or self.history_drag_name is not None or self.history_dimension_drag is not None
                or self.history_dimension_editor_index is not None):
            raise ValueError('Finish the active operation before adding a constraint.')
        self._prepare_named_sketch()
        if self.history_edit_graph.results[self.history_edit_id].constraint_status is None:
            raise ValueError('Draw sketch geometry before adding a constraint.')
        if mode == 'polygon':
            from UI.model.sketch_polygon_session import PolygonConstraintSession
            self.sketch_modifier = PolygonConstraintSession(self)
        else:
            self.sketch_modifier = SketchConstraintSession(self, mode)
        self.sketch_modifier.russian = russian
        self.sketch_modifier.preselect(self._selected_sketch_points(), self._selected_sketch_segment_actors())

    def start_sketch_dimension(self, mode, edit_value=None, *, inline=None):
        from UI.model.sketch_dimension_session import SketchDimensionSession
        self._prepare_named_sketch()
        self.sketch_modifier = SketchDimensionSession(self, mode, edit_value, inline=inline)
        self.sketch_modifier.preselect(self._selected_sketch_points(), self._selected_sketch_segment_actors())

    def start_control_knot_insert(self, index):
        from UI.model.sketch_control_refine_session import SketchControlRefineSession

        self._prepare_named_sketch()
        self.sketch_modifier = SketchControlRefineSession(self, index)
        self.sketch_activity_callback()

    def start_sketch_break(self):
        from UI.model.sketch_break_session import SketchBreakSession
        self._prepare_named_sketch()
        self.sketch_modifier = SketchBreakSession(self)
        self.sketch_modifier.preselect(self._selected_sketch_segment_actors())

    def start_sketch_fit_tangent(self, index, end, *, interior=False, periodic=False):
        from UI.model.sketch_fit_tangent_session import SketchFitTangentSession
        self._prepare_named_sketch()
        self.sketch_modifier = SketchFitTangentSession(self, index, end, interior=interior, periodic=periodic)

    def start_sketch_conic_rho(self, index):
        from UI.model.sketch_conic_session import SketchConicRhoSession
        self._prepare_named_sketch()
        self.sketch_modifier = SketchConicRhoSession(self, index)
        self.sketch_activity_callback()

    def start_sketch_fit_curvature(self, index, station, *, periodic=False):
        from UI.model.sketch_fit_curvature_session import SketchFitCurvatureSession
        self._prepare_named_sketch()
        self.sketch_modifier = SketchFitCurvatureSession(self, index, station, periodic=periodic)
        self.sketch_activity_callback()

    def start_sketch_fit_insert(self, index):
        from UI.model.sketch_fit_insert_session import SketchFitInsertSession
        self._prepare_named_sketch()
        self.sketch_modifier = SketchFitInsertSession(self, index)

    def start_sketch_blend(self):
        from UI.model.sketch_blend_session import SketchBlendSession
        self._prepare_named_sketch()
        self.sketch_modifier = SketchBlendSession(self)
        self.status_callback('Blend Curve (G1): hover near an end of the first straight line, then click.')

    def start_sketch_modifier(self, command, distance):
        from UI.model.sketch_modify_session import SketchModifySession
        self._prepare_named_sketch()
        self.sketch_modifier = SketchModifySession(self, command, distance)
        actors = self._selected_sketch_segment_actors() if command in ('trim', 'extend') else ()
        self.sketch_modifier.preselect(actors)

    def start_sketch_offset(self, distance, chain_selection, corner_mode=None, *, both_sides=None, expression=None,
                            match_topology=None):
        from UI.model.sketch_offset_session import SketchOffsetSession
        self._prepare_named_sketch()
        self.sketch_modifier = SketchOffsetSession(self, distance, chain_selection, corner_mode,
                                                   both_sides=both_sides, expression=expression,
                                                   match_topology=match_topology)
        self.sketch_modifier.preselect(self._selected_sketch_segment_actors())

    def start_sketch_corner(self, command, size, *, mode=None, secondary=None, intersection=None, parallel=None):
        from UI.model.sketch_corner_session import SketchCornerSession
        self._prepare_named_sketch()
        self.sketch_modifier = SketchCornerSession(self, command, size, mode=mode, secondary=secondary,
                                                   intersection=intersection, parallel=parallel)
        self.sketch_modifier.preselect(self._selected_sketch_segment_actors())

    def start_sketch_mirror(self):
        from UI.model.sketch_mirror_session import SketchMirrorSession
        self._prepare_named_sketch()
        self._start_sketch_transform(SketchMirrorSession(self))

    def edit_sketch_mirror(self, identifier):
        from UI.model.sketch_mirror_session import EditSketchMirrorSession

        self._prepare_named_sketch()
        session = EditSketchMirrorSession(self, identifier)
        self.sketch_modifier = session
        self.set_history_selection([], render=False)
        session.refresh_preview()

    def sketch_modifier_grip_at(self, cursor):
        return self._selecting_for_sketch_move() and self.sketch_modifier.grip_at(cursor)

    def start_sketch_move(self, settings, *, controls=None):
        from UI.model.sketch_move_session import SketchMoveSession
        self._prepare_named_sketch()
        if controls is not None:
            controls.set_variables()
        self._start_sketch_transform(SketchMoveSession(self, settings, controls=controls))

    def start_sketch_scale(self, factor):
        from UI.model.sketch_scale_session import SketchScaleSession
        self._prepare_named_sketch()
        self._start_sketch_transform(SketchScaleSession(self, factor))

    def start_sketch_pattern(self, kind, settings, *, suppressed=None, authored=None, canvas_suppression=None):
        from UI.model.sketch_pattern_session import SketchPatternSession
        self._prepare_named_sketch()
        self._start_sketch_transform(SketchPatternSession(self, kind, settings, suppressed=suppressed, authored=authored,
                                                         canvas_suppression=canvas_suppression))

    def edit_sketch_rectangular_pattern(self, pattern_id, settings, authored, suppressed, *, canvas_suppression=None):
        self.edit_sketch_pattern('rectangular', pattern_id, settings, authored, suppressed,
                                 canvas_suppression=canvas_suppression)

    def edit_sketch_pattern(self, kind, pattern_id, settings, authored, suppressed, *, canvas_suppression=None):
        from UI.model.sketch_pattern_session import SketchPatternSession

        self._prepare_named_sketch()
        session = SketchPatternSession(self, kind, settings, suppressed=suppressed,
                                       edit_id=pattern_id, authored=authored, canvas_suppression=canvas_suppression)
        self.sketch_modifier = session
        self.set_history_selection([], render=False)
        session.refresh_preview()

    def _start_sketch_transform(self, session):
        selected = [item for item in self.history_selection_items if item[0] in ('point', 'entity')]
        self.sketch_modifier = session
        self.set_history_selection([], render=False)
        session.select_scene_sources(selected)

    def stop_sketch_modifier(self):
        if self.sketch_modifier is None:
            return False
        scene_sources = getattr(self.sketch_modifier, 'scene_sources', None)
        selected = scene_sources() if scene_sources is not None else None
        self.clear_scene_hover(render=False)
        self.sketch_modifier.close()
        self.sketch_modifier = None
        if selected is not None:
            self.set_history_selection(selected)
        self.status_callback('Sketch tool stopped.')
        return True

    def sketch_link_sources(self, kind=None):
        graph = self.history_edit_graph if self.history_edit_id is not None else self.parametric_graph
        if graph is None:
            return []
        features = graph.features
        if self.history_edit_id is not None:
            position = next(i for i, feature in enumerate(features) if feature.id == self.history_edit_id)
            features = features[:position]
        if kind == 'projection_face':
            from UI.model.sketch_projection_support import projection_support_faces

            return [feature for feature in reversed(features)
                    if projection_support_faces(graph.results.get(feature.id))]
        if kind == 'sketch_curve':
            return [feature for feature in reversed(features)
                    if feature.kind in ('planar_sketch', 'rectangle_sketch', 'spatial_sketch')
                    and projectable_sketch_curves(graph.results.get(feature.id))]
        return [feature for feature in reversed(features)
                if hasattr(result := graph.results.get(feature.id), 'solids') and result.solids()
                and (kind != 'vertex' or result.vertices())]

    def _capture_sketch_link_selection(self, before=None):
        graph = self.parametric_graph
        if graph is None:
            return {}
        sources = []
        for feature in graph.features:
            if feature.id == before:
                break
            if feature.id in graph.results:
                sources.append(feature.id)
        selected = {}
        selected_curves = {}
        for actor, (source_id, index) in self.sketch_curve_sources.items():
            if actor in self.selected_scene_actors and actor.GetVisibility() and source_id in sources:
                selected_curves.setdefault(source_id, []).append(index)
        if len(selected_curves) == 1:
            selected['sketch_curve'] = next(iter(selected_curves.items()))
        if self.current_part is None:
            return selected
        for kind, ids in (('edge', self.selected_edge_indices), ('face', self.selected_face_ids)):
            if not ids:
                continue
            entities = 'edges' if kind == 'edge' else 'faces'
            shown = getattr(self.current_part, entities)()
            picked = [shown[i] for i in sorted(ids)]
            for source_id in reversed(sources):
                shape = graph.results[source_id]
                if not hasattr(shape, 'solids') or not shape.solids():
                    continue
                if shape is self.current_part:
                    indices = sorted(ids)
                else:
                    available = {entity: i for i, entity in enumerate(getattr(shape, entities)())}
                    if not all(entity in available for entity in picked):
                        continue
                    indices = [available[entity] for entity in picked]
                body_names = graph.body_names.get(source_id)
                try:
                    references = {index: make_reference(source_id, shape, kind, index, body_names)
                                  for index in indices}
                except ValueError:
                    continue
                selected[kind] = source_id, list(references.values())
                if kind == 'face':
                    bodies = {}
                    for index in indices:
                        owner = body_index_for_face(shape, index)
                        if owner is not None:
                            bodies.setdefault(owner, index)
                    if bodies:
                        selected['body'] = source_id, [references[index] for index in bodies.values()]
                break
        return selected

    def _preselected_sketch_link(self, kind, single=False):
        source, targets = self.sketch_link_preselection.get(kind, (None, ()))
        if single and len(targets) != 1:
            return None, ()
        return source, targets

    def preselected_sketch_link_source(self, kind, single=False):
        return self._preselected_sketch_link(kind, single)[0]

    def project_sketch_component_origin(self, source_id, occurrence, pose, *, keep_link=True):
        return self.project_sketch_component_origins(((source_id, occurrence, pose),), keep_link=keep_link)

    def project_sketch_component_origins(self, reviewed, *, keep_link=True, review_placement=False):
        from UI.model.sketch_component_origin import project_reviewed_origins

        reviewed = tuple(reviewed)
        if not self.sketch_editing:
            raise ValueError('Select a sketch plane first.')
        new = self.history_edit_id is None
        if new:
            if self.parametric_graph is None and self.current_part is not None:
                raise ValueError('Convert the legacy model to parametric before using this command.')
            graph, key = self.new_sketch_candidate(allow_empty=True)
        else:
            graph, key = self.merged_history_graph(), self.history_edit_id
        candidate = project_reviewed_origins(graph, key, self.active_component_occurrence, reviewed,
                                             keep_link=keep_link, review_placement=review_placement)
        if new:
            self.promote_current_sketch(allow_empty=True, draft=(graph, key))
        else:
            self.flush_history_tools(candidate=graph)
        self.record_sketch_constraint_change(candidate, before_graph=graph)
        self.history_edit_graph = candidate
        self.history_selection = None
        self.render_history_sketch()
        if len(reviewed) == 1:
            self.status_callback('Component origin projected onto the sketch plane.' if keep_link
                                 else 'Component origin saved as an independent sketch point.')
        else:
            self.status_callback('Component origins projected onto the sketch plane.' if keep_link
                                 else 'Component origins saved as independent sketch points.')
        return True

    def start_sketch_surface_projection(self, source_id, target_id, settings, *, repair_id=None, sketch_pair=False, face_pair=False,
                                       translate=str, target_catalog=None, direction_reference=None):
        from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
        if not self.sketch_editing:
            raise ValueError('Select a sketch plane first.')
        target_kind = 'sketch_curve' if sketch_pair else 'projection_face'
        source_kind = 'projection_face' if face_pair else 'sketch_curve'
        if ((sketch_pair and face_pair) or source_id == target_id
                or not any(item.id == source_id for item in self.sketch_link_sources(source_kind))
                or not any(item.id == target_id for item in self.sketch_link_sources(target_kind))):
            raise ValueError('Choose two different sketches earlier in the Timeline.' if sketch_pair
                             else 'Choose two different solid or surface features earlier in the Timeline.' if face_pair
                             else 'Choose a source sketch and target body earlier in the Timeline.')
        eligible = {item.id for item in self.sketch_link_sources('projection_face')}
        target_catalog = {key: name for key, name in (target_catalog or {}).items()
                          if key in eligible and key != source_id}
        if self.history_edit_id is None:
            self.promote_current_sketch(allow_empty=True)
        else:
            self.flush_history_tools()
        self.sketch_modifier = SketchSurfaceProjectionSession(self, source_id, target_id, settings,
                                                                repair_id=repair_id, sketch_pair=sketch_pair, face_pair=face_pair,
                                                                translate=translate, target_catalog=target_catalog,
                                                                direction_reference=direction_reference)

    def start_sketch_link(self, command, kind, source_id=None, replace_id=None, *, repair_lost=False):
        from UI.model.sketch_link_session import SketchLinkSession
        if command == 'project_surface':
            raise ValueError('Use Project to Surface to choose both a source segment and a target face.')
        if not self.sketch_editing:
            raise ValueError('Select a sketch plane first.')
        if replace_id is not None:
            graph = self.history_edit_graph
            feature = next((item for item in graph.features if item.id == self.history_edit_id), None) if graph else None
            if feature is None or not any(item['id'] == replace_id and item['operation'] == command and item['kind'] == kind
                                          for item in feature.parameters.get('links', [])):
                raise ValueError('Select a matching sketch link to repair.')
        if repair_lost:
            from UI.model.sketch_lost_projections import lost_projections
            if not any(row.identifier == replace_id and row.can_relink
                       for row in lost_projections(self.history_edit_graph, self.history_edit_id)):
                raise ValueError('Select an unresolved single-entity projection to repair.')
        sources = self.sketch_link_sources(kind)
        source_label = 'sketch with curves' if kind == 'sketch_curve' else 'solid'
        if not sources:
            raise ValueError(f'This command needs an earlier {source_label} in the Timeline.')
        preselected = ()
        selected_source, targets = self._preselected_sketch_link(kind, single=replace_id is not None)
        if selected_source is not None and source_id in (None, selected_source):
            source_id, preselected = selected_source, targets
        source_id = source_id or sources[0].id
        if not any(feature.id == source_id for feature in sources):
            raise ValueError(f'Choose a {source_label} from before this sketch.')
        if self.history_edit_id is None:
            self.promote_current_sketch(allow_empty=True)
        else:
            self.flush_history_tools()
        if preselected and kind != 'sketch_curve':
            graph = self.history_edit_graph
            try:
                preselected = [resolve_reference(reference, graph.results[source_id], source_id,
                                                 body_names=graph.body_names.get(source_id)) for reference in preselected]
            except ValueError:
                self.sketch_link_preselection.pop(kind)
                self.sketch_modifier = SketchLinkSession(self, command, kind, source_id, replace_id, repair_lost=repair_lost)
                self.status_callback('The previous selection could not be resolved. Select the source again in the scene.')
                return
        self.sketch_modifier = SketchLinkSession(self, command, kind, source_id, replace_id, preselected=preselected, repair_lost=repair_lost)
        if preselected:
            self.sketch_link_preselection.pop(kind)
            return
        entity = 'sketch curve' if kind == 'sketch_curve' else kind
        self.status_callback(f'{command.title()}: hover over a {entity} on the replacement source.' if replace_id
                             else f'{command.title()}: hover over a source {entity} to preview.')

    def break_sketch_link(self, link_id):
        self.break_sketch_links([link_id])

    def selected_sketch_links(self):
        return [value for kind, value in self.history_selection_items if kind == 'link']

    def break_sketch_links(self, link_ids):
        from UI.model.sketch_lost_projections import detach_sketch_links

        if not self.sketch_editing or self.history_edit_id is None:
            raise ValueError('Edit a sketch with linked geometry first.')
        links = tuple(link_ids)
        candidate = detach_sketch_links(self.history_edit_graph, self.history_edit_id, links)
        self.record_sketch_constraint_change(candidate)
        self.history_edit_graph = candidate
        self.history_selection = None
        self.render_history_sketch()
        label = 'Link broken' if len(links) == 1 else f'{len(links)} links broken'
        self.status_callback(f'{label}. The curves and points remain in the sketch.')

    @staticmethod
    def sketch_edge_mesh(edge):
        from OCP.Standard import Standard_Failure
        from UI.model.display_edges import sample_display_edge

        # A small ellipse can fill the viewport. Sample its bends, not a
        # fixed number of segments per millimetre. Straight lines need two.
        length = edge.length
        if isinstance(edge, cad_core.Edge):
            try:
                points = sample_display_edge(edge, max(1e-7, length * .00006), .024)
            except (Standard_Failure, RuntimeError, ValueError):
                points = None
            if points is not None:
                return pv.lines_from_points(points if edge.is_forward else points[::-1].copy())
        # Composite paths and degenerate edges have no single curve adaptor.
        count = max(2, min(257, int(length * 8) + 2))
        if edge.geom_type != cad_core.GeomType.LINE:
            count = max(33, count)
        vertices = np.asarray([tuple(edge.position_at(t)) for t in np.linspace(0, 1, count)])
        return pv.lines_from_points(vertices)

    def draw_sketch_edge(self, edge, color, width, pickable=True):
        actor = self.plotter.add_mesh(self.sketch_edge_mesh(edge), color=color, line_width=width,
                                      pickable=pickable, reset_camera=False, render=False)
        self._offset_sketch_stroke(actor)
        return actor

    @staticmethod
    def _offset_sketch_stroke(actor):
        # A sketch on a solid face is coplanar with the tessellated surface.
        # Bias only the drawn stroke, not CAD points, picking, or the work plane.
        if isinstance(actor, vtk.vtkActor) and (mapper := actor.GetMapper()) is not None:
            mapper.SetResolveCoincidentTopologyToPolygonOffset()
            mapper.SetRelativeCoincidentTopologyLineOffsetParameters(0, -8)

    @property
    def history_selection(self):
        return self.history_selection_items[-1] if self.history_selection_items else None

    @history_selection.setter
    def history_selection(self, value):
        self.history_selection_items = [] if value is None else [value]
        self.history_selected_segments = []

    def _sketch_clipboard_available(self):
        return (self.sketch_editing and self.scene_selection_enabled()
                and self.sketch_modifier is None and self.active_tool is None)

    def copy_sketch_geometry(self, *, independent_blend=False):
        if not self._sketch_clipboard_available():
            raise ValueError('Finish the active tool before copying sketch geometry.')
        if not self.history_selection_items:
            raise ValueError('Select sketch geometry to copy.')
        self._prepare_named_sketch()
        from UI.model.sketch_clipboard import capture_sketch_selection
        return capture_sketch_selection(self.history_edit_graph, self.history_edit_id,
                                        self.history_selection_items, self.history_selected_segments,
                                        independent_blend=independent_blend)

    def paste_sketch_geometry(self, payload, cursor=None):
        if not self._sketch_clipboard_available():
            raise ValueError('Open an editable planar sketch before pasting.')
        anchor = self.get_local_pos_in_sketch(
            self._screen_to_drawing_plane(self.active_center, self.active_normal, cursor=cursor))
        if self.history_edit_id is None:
            self.promote_current_sketch(allow_empty=True)
        else:
            self.flush_history_tools()
        candidate, selection = payload.paste(self.history_edit_graph, self.history_edit_id, anchor)
        self.record_sketch_constraint_change(candidate)
        self.history_edit_graph = candidate
        self.history_selection_items = selection
        self.history_selected_segments = []
        self.render_history_sketch()
        self.project_selection.changed()
        self.sketch_activity_callback()
        return True

    def set_history_selection(self, targets, render=True, segments=()):
        self.clear_scene_hover(render=False)
        self.history_selection_items = list(targets)
        self.history_selected_segments = list(segments)
        selected = set(self.history_selection_items)
        active_segments = set(self._history_segment_selection())
        related = self._selected_history_annotation_sources()
        for index in (*self.history_constraint_labels, *self.history_dimension_lines):
            self._style_history_annotation(index, selected=('constraint', index) in selected)
        self.history_offset_badges.update_selection(selected)
        self.history_pattern_badges.update_selection(selected)
        sketch = self.history_edit_graph.results[self.history_edit_id]
        tools = sketch.tools
        from UI.model.sketch_offset import offset_curve_id
        offset_names = {name for name, _ in sketch.offset_edges}
        corner_names = {name for name, _ in sketch.corner_edges}
        associative_names = {name for name, _ in (*sketch.pattern_edges, *sketch.mirror_edges)}
        associative_construction = sketch.pattern_construction_edges | sketch.mirror_construction_edges
        detached_names = {name for name, _ in sketch.detached_edges}
        for actor, (index, segment, _, _) in self.history_segment_actors.items():
            if index < 0:
                active = actor in related
                if segment in offset_names:
                    normal = '#087f84'
                    active = active or ('offset', offset_curve_id(segment)) in selected
                elif segment in corner_names:
                    normal = '#087f84'
                    active = active or ('corner', segment) in selected
                elif segment in associative_names:
                    normal = '#43889d' if segment in associative_construction else '#087f84'
                elif segment in detached_names:
                    normal = '#2663a0'
                else:
                    continue
                actor.GetProperty().SetColor(*pv.Color(SELECTION_COLOR if active else normal).float_rgb)
                continue
            active = (index, segment) in active_segments or actor in related
            key = index, segment
            color = self._history_curve_color(tools[index], active, key in self.history_fixed_curves,
                                              key in self.history_solved_curves)
            actor.GetProperty().SetColor(*pv.Color(color).float_rgb)
            actor.GetProperty().SetLineWidth(3 if active else 2)
        for name, actor in self.history_point_actors.items():
            if isinstance(name, str):
                color = self._history_point_color(name, sketch.constraint_status,
                                                  ('point', name) in selected or actor in related)
                actor.GetProperty().SetColor(*pv.Color(color).float_rgb)
        for actor in self.history_mirror_point_actors:
            actor.GetProperty().SetColor(*pv.Color(SELECTION_COLOR if actor in related else '#087f84').float_rgb)
        for actor, (link_id, color) in self.history_link_actors.items():
            if ('link', link_id) in selected or actor in related:
                color = SELECTION_COLOR
            actor.GetProperty().SetColor(*pv.Color(color).float_rgb)
        if render:
            self.plotter.render()
        self.project_selection.changed()
        self.sketch_activity_callback()

    def sketch_input_changed(self, tool):
        if (self.active_tool is tool and not tool.is_drawing
                and (tool.type not in ('spline', 'fit_spline', 'nurbs', 'periodic_nurbs')
                     or getattr(tool, 'kind', None) == 'conic')):
            self.active_tool = None
            self.publish_sketch_constraints(tool)
            if continuation := getattr(tool, 'continue_after_placement', None):
                del tool.continue_after_placement
                continuation()
        self.sketch_activity_callback()

    def publish_sketch_constraints(self, tool):
        from UI.model.sketch_capture import BUILTIN_LOOPS
        has_constraints = (getattr(tool, 'type', None)=='slot' or getattr(tool, 'kind', None) in BUILTIN_LOOPS
                           or getattr(tool, 'placed_precision', None)
                           or getattr(tool, 'point_snaps', None) or getattr(tool, 'arc_start_support', None)
                           or getattr(tool, 'tangent_lines', None) or getattr(tool, 'placed_tangent_supports', None))
        if not has_constraints or (self.parametric_graph is None and self.current_part is not None):
            return
        try:
            self._prepare_named_sketch()
        except (ValueError, RuntimeError) as exc:
            self.status_callback(str(exc))

    def _history_whole_entities(self):
        return ({ref for kind, ref in self.history_selection_items if kind == 'entity'}
                - {index for index, _ in self.history_selected_segments})

    def _history_segment_selection(self):
        whole = self._history_whole_entities()
        segments = self.history_selected_segments.copy()
        segments.extend((index, segment) for index, segment, _, _ in self.history_segment_actors.values()
                        if index in whole)
        return segments

    def _selected_sketch_segment_actors(self):
        actors = {(index, segment): actor for actor, (index, segment, _, _) in self.history_segment_actors.items()}
        return [actors[key] for key in self._history_segment_selection() if key in actors]

    def _selected_sketch_points(self):
        return [ref for kind, ref in self.history_selection_items if kind == 'point']

    def _light_sketch_canvas(self):
        renderer = getattr(self.plotter, 'renderer', None)
        color = renderer.GetBackground() if isinstance(renderer, vtk.vtkRenderer) else (.95, .95, .95)
        return sum(a * b for a, b in zip(color, (.2126, .7152, .0722))) > .55

    def _history_curve_color(self, tool, selected, fixed=False, solved=False):
        if selected:
            return SELECTION_COLOR
        if fixed:
            return '#54bc79'
        if tool.is_construction:
            return '#43889d'
        if getattr(tool, 'is_centerline', False):
            return '#c48243'
        if solved:
            return '#242424' if self._sketch_light else '#d0dbe7'
        return '#155291' if self._sketch_light else '#5597f3'

    def find_underconstrained_sketch_geometry(self):
        if not self.scene_selection_enabled() or not self.sketch_editing or self.sketch_modifier is not None:
            return False
        try:
            self._prepare_named_sketch()
        except (ValueError, RuntimeError) as exc:
            self.status_callback(str(exc))
            return False
        state = self.history_edit_graph.results[self.history_edit_id].constraint_status
        if state is None:
            return False
        segments = [ref[:2] for actor, ref in self.history_segment_actors.items()
                    if ref[:2] in self.history_free_curves and actor.GetVisibility()]
        targets = list(dict.fromkeys(('entity', index) for index, _ in segments))
        targets.extend(('point', name) for name, actor in self.history_point_actors.items()
                       if name in state.movable_points and actor.GetVisibility())
        self.set_history_selection(targets, segments=segments)
        dof = state.degrees_of_freedom
        self.status_callback(f'Remaining sketch degrees of freedom: {dof}.' if dof else 'Sketch is fully constrained.')
        return bool(targets)

    def set_sketch_display(self, key, visible):
        self.sketch_display[key] = visible
        if self.history_edit_id is not None:
            self.render_history_sketch()
        elif self.sketch_editing:
            self.redraw_sketch_geometry()

    def set_sketch_linetype(self, kind, *, apply_selection=True):
        if kind not in ('standard', 'construction', 'centerline'):
            raise ValueError('Unknown sketch linetype.')
        selected = self._history_whole_entities() if apply_selection else ()
        if not selected or self.history_edit_graph is None:
            self.construction_mode = kind == 'construction'
            self.centerline_mode = kind == 'centerline'
            return
        graph = self.history_edit_graph
        feature = next(item for item in graph.features if item.id == self.history_edit_id)
        params = deepcopy(feature.parameters)
        entities = params['entities']
        for index in selected:
            entity = entities[index]
            if kind == 'centerline' and entity['type'] != 'line':
                continue
            entity['construction'] = kind == 'construction'
            if kind == 'centerline':
                entity['centerline'] = True
            else:
                entity.pop('centerline', None)
        candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
        candidate.edit(feature.id, parameters=params)
        self.construction_mode = kind == 'construction'
        self.centerline_mode = kind == 'centerline'
        self.history_edit_graph = candidate
        self.render_history_sketch()

    @staticmethod
    def _history_point_color(name, state, selected):
        if selected:
            return SELECTION_COLOR
        return '#4177a5' if state is None or name in state.movable_points else '#555b60'

    def preview_browser_sketch_annotation(self, index):
        if self.history_edit_id is None or self.sketch_modifier is not None or self.interaction_locked:
            return
        if index is None:
            if self.hover_target is not None and self.hover_target[0] == 'constraint':
                self.clear_scene_hover()
            return
        self.clear_scene_hover(render=False)
        self.hover_target = 'constraint', index
        self.hover_actor = self._draw_history_hover('constraint', index)
        self.plotter.render()

    def _selected_history_annotation_sources(self):
        related = {actor for kind, index in self.history_selection_items if kind == 'constraint'
                   for actor in self.history_constraint_sources.get(index, ())}
        related.update(actor for kind, identifier in self.history_selection_items if kind == 'offset'
                       for actor in self.history_offset_badges.sources.get(identifier, ()))
        related.update(actor for kind, identifier in self.history_selection_items if kind == 'pattern'
                       for actor in self.history_pattern_badges.related.get(identifier, ()))
        return related

    def _style_history_annotation(self, index, *, selected=False, hover=False):
        if index in self.history_constraint_labels:
            self.history_constraint_badges.style(index, selected=selected, hover=hover)
        if (actor := self.history_dimension_lines.get(index)) is not None:
            from UI.model.sketch_dimension_session import style_dimension
            color = SELECTION_COLOR if selected else HOVER_COLOR if hover else None
            style_dimension(self.plotter, actor, self.history_dimension_text.get(index),
                            color=color, highlight=selected or hover)

    def _history_dimension_at(self, cursor=None, *, exact=False):
        if 'constraint' in self.scene_filters and self.history_dimension_labels:
            from UI.model.sketch_dimension_session import dimension_label_at
            return dimension_label_at(self, cursor=cursor, exact=exact)
        return None

    def begin_placed_dimension_drag(self, cursor):
        if (not self.sketch_editing or self.history_edit_id is None or self.sketch_modifier is not None
                or self.active_tool is not None or self.interaction_locked or self.history_dimension_projection is None
                or self.history_dimension_drag is not None):
            return None
        index = self._history_dimension_at(cursor, exact=True)
        if index is None:
            if (self.history_constraint_at(cursor, include_dimensions=False) is not None
                    or self.history_offset_at(cursor) is not None or self.history_pattern_at(cursor) is not None):
                return None
            index = self._history_dimension_at(cursor)
        if index is None or index not in self.history_dimension_projection.dimensions:
            return None
        from UI.model.sketch_dimension_session import PlacedDimensionDrag
        try:
            self.history_dimension_drag = PlacedDimensionDrag(self, index, cursor)
            return self.history_dimension_drag
        except ValueError:
            return None

    def history_constraint_at(self, cursor=None, *, include_dimensions=True):
        if 'constraint' not in self.scene_filters:
            return None
        if self.history_constraint_labels:
            point = self.plotter.iren.get_event_position() if cursor is None else cursor
            if (index := self.history_constraint_badges.hit(point)) is not None:
                return index
        return self._history_dimension_at(cursor) if include_dimensions else None

    def select_history_constraint(self, index, *, extend=False, toggle=False):
        if (not self.sketch_editing or self.interaction_locked or self.history_edit_id is None
                or self.sketch_modifier is not None or self.active_tool is not None
                or index not in self.history_constraint_labels):
            return False
        self._apply_history_selection_hits([('constraint', index)], extend or toggle, toggle=toggle)
        selected = [i for kind, i in self.history_selection_items if kind == 'constraint']
        if not selected:
            self.status_callback('')
        elif len(selected) == 1:
            _, label = self.history_constraint_labels.get(selected[0], (None, 'Dimension'))
            title = label.replace('_', ' ').capitalize()
            self.status_callback(f'{title} selected. Press Delete to remove it.')
        else:
            self.status_callback(f'{len(selected)} constraints selected. Press Delete to remove them.')
        return True

    def history_offset_at(self, cursor=None):
        if 'constraint' not in self.scene_filters or not self.history_offset_badges.labels:
            return None
        point = self.plotter.iren.get_event_position() if cursor is None else cursor
        return self.history_offset_badges.offset_at(point)

    def history_pattern_at(self, cursor=None):
        if 'constraint' not in self.scene_filters or not self.history_pattern_badges.labels:
            return None
        point = self.plotter.iren.get_event_position() if cursor is None else cursor
        return self.history_pattern_badges.pattern_at(point)

    def _pick_history_selection(self, named_only=False, include_references=False, by_segment=False, *,
                                filtered=False, constraints=False):
        if constraints and (index := self.history_constraint_at(include_dimensions=False)) is not None:
            return 'constraint', index
        if constraints and (identifier := self.history_offset_at()) is not None:
            return 'offset', identifier
        if constraints and (identifier := self.history_pattern_at()) is not None:
            return 'pattern', identifier
        points_ok = not filtered or 'point' in self.scene_filters
        name = self._history_handle_at_cursor(named_only=named_only) if points_ok else None
        if name is not None:
            return ('point' if isinstance(name, str) else 'radius', name)
        # A floating number can overlap a point (for example a dimension
        # placed at the midpoint of a neighbouring segment). Keep the point
        # draggable; the rest of the text badge is still selectable.
        if constraints and (index := self._history_dimension_at()) is not None:
            return 'constraint', index
        if include_references and points_ok:
            picker = self._pick_actor([*self.history_reference_points, *self.history_mirror_point_actors], tolerance=.006)
            if picker is not None:
                return 'reference', picker.GetActor()
        curves = (dict.fromkeys([*self.history_segment_actors, *self.history_link_actors])
                  if include_references else self.history_entity_actors)
        if filtered:
            allowed = self.scene_filters & {'curve', 'text'}
            if not allowed:
                return None
            if len(allowed) == 1:
                curves = tuple(actor for actor in curves if self._history_actor_filter(actor) in allowed)
        picker = self._pick_actor(curves, tolerance=.006)
        if picker is not None:
            actor = picker.GetActor()
            if actor in self.history_entity_actors:
                index = self.history_entity_actors[actor]
                if by_segment and index not in self.history_text_entities:
                    return 'segment', self.history_segment_actors[actor][:2]
                return 'entity', index
            if include_references:
                return 'reference', actor
        return None

    @staticmethod
    def _sketch_hover_stroke(actor):
        """Restore the sampled hover stroke without subdividing every pickable line."""
        mesh = actor.GetMapper().GetInput()
        if mesh.GetNumberOfPoints() != 2 or mesh.GetNumberOfLines() != 1:
            return mesh
        # A straight sketch edge has just its endpoints in the display cache.
        # Keep the original stroke density for the overlay alone. Interpolate
        # the displayed endpoints so reversed edges and local axes stay exact.
        start, end = mesh.GetPoint(0), mesh.GetPoint(1)
        length = np.linalg.norm(np.subtract(end, start))
        count = max(2, min(257, int(length * 8) + 2))
        return pv.lines_from_points(np.linspace(start, end, count))

    def _draw_history_hover(self, kind, value, *, force=False):
        selection = self.sketch_modifier.selected if self._selecting_for_sketch_move() else self.history_selection_items
        if not force and kind != 'constraint' and (kind, value) in selection:
            return None
        if not force and kind == 'reference' and value in self.history_link_actors:
            if ('link', self.history_link_actors[value][0]) in selection:
                return None
        if kind in ('offset', 'pattern'):
            if kind == 'offset':
                self.history_offset_badges.style_offset(value, selected=(kind, value) in selection, hover=True)
                actors = self.history_offset_badges.actors(value)
            else:
                self.history_pattern_badges.style_pattern(value, selected=(kind, value) in selection, hover=True)
                actors = self.history_pattern_badges.related.get(value, ())
            meshes = [actor.GetMapper().GetInput() for actor in actors if actor.GetVisibility()]
            if meshes:
                return self._highlight_geometry(meshes[0] if len(meshes) == 1 else pv.merge(meshes, merge_points=False),
                                                HOVER_COLOR, width=4, size=13)
            return None
        if kind == 'constraint':
            self._style_history_annotation(value, selected=(kind, value) in selection, hover=True)
            sources = self.history_constraint_sources.get(value, ())
            meshes = [actor.GetMapper().GetInput() for actor in sources if actor.GetVisibility()]
            if meshes:
                mesh = meshes[0] if len(meshes) == 1 else pv.merge(meshes, merge_points=False)
                return self._highlight_geometry(mesh, HOVER_COLOR, width=4, size=13)
            return None
        if kind == 'segment':
            if not force and value in self._history_segment_selection():
                return None
            actor = next(actor for actor, item in self.history_segment_actors.items() if item[:2] == value)
            mesh = self._sketch_hover_stroke(actor)
        elif kind == 'entity':
            meshes = [actor.GetMapper().GetInput() for actor, index in self.history_entity_actors.items() if index == value]
            mesh = meshes[0] if len(meshes) == 1 else pv.merge(meshes, merge_points=False)
        elif kind == 'link':
            meshes = [actor.GetMapper().GetInput() for actor, (link_id, _) in self.history_link_actors.items()
                      if link_id == value and actor.GetVisibility()]
            if not meshes:
                return None
            mesh = meshes[0] if len(meshes) == 1 else pv.merge(meshes, merge_points=False)
        else:
            actor = value if kind == 'reference' else self.history_point_actors[value]
            mesh = actor.GetMapper().GetInput()
        return self._highlight_geometry(mesh, HOVER_COLOR, width=4, size=14)

    def _history_actor_filter(self, actor):
        return 'text' if self.history_entity_actors.get(actor) in self.history_text_entities else 'curve'

    def _select_history_rectangle(self, window, extend, subtract=False, toggle=False):
        curves = {}
        for actor, index in self.history_entity_actors.items():
            if self._history_actor_filter(actor) in self.scene_filters and actor.GetVisibility() and actor.GetPickable():
                curves.setdefault(index, []).append(actor)
        targets, segments = [], []
        for index, actors in curves.items():
            hits = [actor for actor in actors if window.matches_actor(actor)]
            if hits and (window.crossing or len(hits) == len(actors)):
                targets.append(('entity', index))
                if index not in self.history_text_entities:
                    segments.extend(self.history_segment_actors[actor][:2] for actor in hits)
        targets.extend(('point', name) for name, actor in self.history_point_actors.items()
                       if 'point' in self.scene_filters and isinstance(name, str) and actor.GetVisibility() and actor.GetPickable()
                       and window.matches_actor(actor))
        if not self._selecting_sketch_sources():
            targets.extend(('link', link_id) for actor, (link_id, _) in self.history_link_actors.items()
                           if 'curve' in self.scene_filters and actor.GetVisibility() and actor.GetPickable()
                           and window.matches_actor(actor))
            targets = [target for target in targets if target[0] != 'entity' or target[1] in self.history_text_entities]
            targets.extend(('segment', segment) for segment in segments)
        if (not self._selecting_sketch_sources() and 'constraint' in self.scene_filters
                and hasattr(window, 'matches_screen_rect')):
            for index in self.history_constraint_badges.labels:
                bounds = self.history_constraint_badges.bounds(index)
                if bounds is not None and window.matches_screen_rect(bounds):
                    targets.append(('constraint', index))
        self._apply_history_selection_hits(targets, extend, toggle=toggle, subtract=subtract)

    def _apply_history_selection_hits(self, hits, extend, *, toggle=False, subtract=False):
        def merge(current, new):
            current, new = dict.fromkeys(current), dict.fromkeys(new)
            if toggle or subtract:
                result = [value for value in current if value not in new]
                return result if subtract else result + [value for value in new if value not in current]
            return list(current | new)

        if self._selecting_sketch_sources():
            self.clear_scene_hover()
            current = self.sketch_modifier.selected if extend else ()
            self.sketch_modifier.select_scene_sources(merge(current, hits), extend=False)
            return

        targets = self.history_selection_items if extend else ()
        segments = self.history_selected_segments if extend else ()
        if extend:
            # Expand ordinary whole-curve selections as before, but keep authored
            # text as one object even when its glyphs consist of many contours.
            whole_curves = self._history_whole_entities() - self.history_text_entities
            segments = [*segments, *((index, segment) for index, segment, _, _ in self.history_segment_actors.values()
                                       if index in whole_curves)]
        segment_hits = [value for kind, value in hits if kind == 'segment']
        latest_segments = merge(segments, segment_hits)
        remaining = merge((target for target in targets if target[0] != 'entity' or target[1] in self.history_text_entities),
                          (target for target in hits if target[0] != 'segment'))
        remaining.extend(dict.fromkeys(('entity', index) for index, _ in latest_segments))
        active = set(remaining)
        order = dict.fromkeys([*targets, *(('entity', value[0]) if kind == 'segment' else (kind, value)
                                          for kind, value in hits)])
        ordered = [target for target in order if target in active]
        ordered.extend(target for target in remaining if target not in order)
        self.set_history_selection(ordered, segments=latest_segments)

    def render_history_sketch(self, graph=None, *, render=True):
        from UI.model.curve_spans import CURVE_TYPES
        from UI.model.sketch_point_drag import spline_frame_mesh, unused_spline_nodes
        from UI.model.feature_graph import resolve_parameters
        from UI.model.sketch_dimensions import DIMENSION_NAMES, dimension_annotation, radial_display_kind
        from UI.model.sketch_dimension_session import DimensionProjection
        from UI.model.sketch_constraints import segment_reference
        from UI.model.sketch_curve_status import SketchCurveStatus

        self.clear_history_sketch_actors()
        self._sketch_light = self._light_sketch_canvas()
        graph = self.history_edit_graph if graph is None else graph
        sketch = graph.results[self.history_edit_id]
        feature = next(item for item in graph.features if item.id == self.history_edit_id)
        links = feature.parameters.get('links', [])
        edge_links = {name: link['id'] for link in links for name, _ in link.get('fallback', {}).get('edges', [])}
        # The sketch flattens these points in link order, matching the saved point counts.
        point_links = [link['id'] for link in links for _ in link.get('fallback', {}).get('points', [])]
        entities = feature.parameters.get('entities', [])
        constraints = feature.parameters.get('constraints', [])
        reference_actors = {}
        state = sketch.constraint_status
        curve_status = SketchCurveStatus(state, constraints)
        selected_targets = set(self.history_selection_items)
        selected_entities = self._history_whole_entities()
        selected_segments = set(self.history_selected_segments)
        empty_splines = set()
        for entity_index, tool in enumerate(sketch.tools):
            if tool.type == 'text':
                self.history_text_entities.add(entity_index)
            editable = entities[entity_index]['type'] not in ('line_blend', 'curve_blend') and (
                tool.type in CURVE_TYPES or tool.type in ('line', 'curve', 'circle'))
            segments = indexed_sketch_edges(tool, self.active_normal)
            for segment, edge in segments:
                selected = entity_index in selected_entities or (entity_index, segment) in selected_segments
                reference = segment_reference(entities, entity_index, segment, ellipses=True)
                key = entity_index, segment
                status = curve_status.classify(entities[entity_index], entity_index, reference)
                fixed = status == 'fixed'
                solved = status in ('fixed', 'constrained')
                if fixed:
                    self.history_fixed_curves.add(key)
                if solved:
                    self.history_solved_curves.add(key)
                elif status == 'mobile':
                    self.history_free_curves.add(key)
                color = self._history_curve_color(tool, selected, fixed, solved)
                actor = self.draw_sketch_edge(edge, color, 3 if selected else 2)
                if reference is not None:
                    reference_actors.setdefault(frozenset(reference[1]), []).append(actor)
                if (tool.is_construction or getattr(tool, 'is_centerline', False)) and not self.sketch_display['construction']:
                    actor.SetVisibility(False)
                self.history_edit_actors.append(actor)
                self.history_entity_actors[actor] = entity_index
                self.history_segment_actors[actor] = (entity_index, segment, edge, editable)
            if entities[entity_index]['type'] in ('spline', 'fit_spline', 'nurbs', 'periodic_nurbs'):
                if not segments:
                    empty_splines.add(entity_index)
                    continue
                if not self.sketch_display['points'] or tool.is_construction and not self.sketch_display['construction']:
                    continue
                actor = self.plotter.add_mesh(spline_frame_mesh(tool), color='#94a5af', line_width=1,
                                              pickable=False, reset_camera=False, render=False)
                self.history_edit_actors.append(actor)
                self.history_spline_frames[entity_index] = actor
        for _, edge in sketch.inline_spatial_edges:
            self.history_edit_actors.append(self.draw_sketch_edge(edge, '#168683', 3, pickable=False))
        if self.sketch_display['points'] and sketch.inline_spatial_points:
            actor = self.plotter.add_mesh(pv.PolyData(np.asarray(sketch.inline_spatial_points)), color='#168683',
                                          point_size=8, pickable=False, reset_camera=False, render=False)
            self.history_edit_actors.append(actor)
        from UI.model.sketch_offset import offset_curve_id
        offset_names = {name for name, _ in sketch.offset_edges}
        issues = graph.link_issues.get(self.history_edit_id, {})
        for name, edge in sketch.corner_edges:
            color = SELECTION_COLOR if ('corner', name) in selected_targets else '#087f84'
            actor = self.draw_sketch_edge(edge, color, 3)
            self.history_edit_actors.append(actor)
            self.history_segment_actors[actor] = (-1, name, edge, False)
        for edges, points, color, linked in ((sketch.linked_edges, sketch.linked_points, '#8c4ac0', True),
                                             (sketch.detached_edges, sketch.detached_points, '#2663a0', False),
                                             (sketch.offset_edges, (), '#087f84', False),
                                             (sketch.mirror_edges, (), '#087f84', False),
                                             (sketch.pattern_edges, (), '#087f84', False)):
            for name, edge in edges:
                off_plane = name in sketch.off_plane_edge_names
                link_id = edge_links.get(name) if linked else None
                edge_color = '#087f84' if off_plane else color
                construction = name in sketch.mirror_construction_edges or name in sketch.pattern_construction_edges
                if construction:
                    edge_color = '#43889d'
                if link_id in issues:
                    edge_color = '#dca730'
                selected_offset = name in offset_names and ('offset', offset_curve_id(name)) in selected_targets
                display_color = SELECTION_COLOR if selected_offset or ('link', link_id) in selected_targets else edge_color
                actor = self.draw_sketch_edge(edge, display_color, 3, pickable=not off_plane or link_id is not None)
                actor.SetVisibility((not linked or self.sketch_display['projected'])
                                    and (not construction or self.sketch_display['construction']))
                self.history_edit_actors.append(actor)
                if link_id is not None:
                    self.history_link_actors[actor] = link_id, edge_color
                if not off_plane:
                    self.history_segment_actors[actor] = (-1, name, edge, False)
            for index, point in enumerate(points):
                link_id = point_links[index] if linked and index < len(point_links) else None
                point_color = '#a35a00' if link_id in issues else color
                display_color = SELECTION_COLOR if ('link', link_id) in selected_targets else point_color
                actor = self.plotter.add_points(np.asarray(tuple(point)), color=display_color, point_size=9,
                                                pickable=True, reset_camera=False, render=False)
                self.history_edit_actors.append(actor)
                self.history_reference_points.append(actor)
                actor.SetVisibility(self.sketch_display['points'] and (not linked or self.sketch_display['projected']))
                if link_id is not None:
                    self.history_link_actors[actor] = link_id, point_color
        for name, point in (*sketch.mirror_points, *sketch.pattern_points):
            actor = self.plotter.add_points(np.asarray(tuple(point)), color='#087f84', point_size=10,
                                            pickable=True, reset_camera=False, render=False)
            self.history_edit_actors.append(actor)
            actor.SetVisibility(self.sketch_display['points'])
            self.history_mirror_point_actors[actor] = name
        state = sketch.constraint_status
        unused_nodes = unused_spline_nodes(entities, empty_splines)
        for name, point in (state.points.items() if state is not None else ()):
            if name in unused_nodes:
                continue
            world = self.get_global_pos_in_sketch(point)
            actor = self.plotter.add_points(world, color=self._history_point_color(name, state, ('point', name) in selected_targets),
                                            point_size=7, pickable=True, render_points_as_spheres=True,
                                            reset_camera=False, render=False)
            self.history_edit_actors.append(actor)
            actor.SetVisibility(self.sketch_display['points'])
            self.history_point_actors[name] = actor
        from UI.model.parametric_sketch import circle_radius_name
        for index, entity in enumerate(feature.parameters.get('entities', [])):
            if entity.get('type') != 'circle' or not isinstance(entity.get('center'), str): continue
            center = state.points[entity['center']]
            radius = state.radii[circle_radius_name(index)]
            world = self.get_global_pos_in_sketch(center + np.array([radius, 0.]))
            actor = self.plotter.add_points(world, color='#e39832', point_size=12, pickable=True,
                                            reset_camera=False, render=False)
            self.history_edit_actors.append(actor)
            actor.SetVisibility(self.sketch_display['points'])
            self.history_point_actors[('radius', index, entity['center'])] = actor
        badge_slots = {}
        variables = graph.values_for(self.history_edit_id)
        for index, constraint in enumerate(constraints):
            sources = []
            for ref in constraint.get('entities', []):
                if isinstance(ref, str):
                    actor = self.history_point_actors.get(ref)
                    if actor is not None:
                        sources.append(actor)
                elif isinstance(ref, (list, tuple)) and all(isinstance(part, (str, int)) for part in ref):
                    if len(ref) == 2 and ref[0] in ('@curve', '@nurbs', '@periodic_nurbs') and type(ref[1]) is int:
                        sources.extend(actor for actor, entity_index in self.history_entity_actors.items()
                                       if entity_index == ref[1])
                        continue
                    curves = reference_actors.get(frozenset(ref), ())
                    sources.extend(curves or (self.history_point_actors[name] for name in ref
                                              if isinstance(name, str) and name in self.history_point_actors))
            if sources:
                self.history_constraint_sources[index] = tuple(dict.fromkeys(sources))
            if state is not None and constraint.get('kind') in DIMENSION_NAMES:
                if not self.sketch_display['dimensions']:
                    continue
                try:
                    annotation = dimension_annotation(constraint, state, variables, self.document_units,
                                                      precision=self.dimension_precision)
                except ValueError:
                    pass
                else:
                    if self.history_dimension_projection is None:
                        self.history_dimension_projection = DimensionProjection(self)
                    actors, label = self.history_dimension_projection.add(index, annotation, radial_display_kind(constraint))
                    self.history_edit_actors.extend(actors)
                    self.history_dimension_labels[index] = label
                    self.history_dimension_lines[index], self.history_dimension_text[index] = actors
                    if index == self.history_dimension_editor_index:
                        actors[1].SetVisibility(False)
                    self._style_history_annotation(index, selected=('constraint', index) in selected_targets)
                    continue
            refs = constraint.get('entities', [])
            kind = constraint.get('kind', 'constraint')
            first = refs[0] if refs else None
            if kind in TANGENCY_SNAPS and len(refs) == 3:
                first = refs[2]
            elif kind in ('tangent_arc_arc', 'tangent_spline_arc', 'curvature_arc_arc', 'curvature_spline_arc',
                              'tangent_spline_spline', 'curvature_spline_spline',
                              'tangent_spline_line', 'curvature_spline_line') and len(refs) == 4:
                first = refs[1]
            if state is None or not self.sketch_display['constraints']:
                continue
            names = first if isinstance(first, (list, tuple)) else (first,)
            points = [state.points[name] for name in names if isinstance(name, str) and name in state.points]
            if kind in ('horizontal', 'vertical') and len(points) == 2:
                points = points[:1]   # Keep one orientation badge next to each starting corner.
            if not points:
                continue
            world = self.get_global_pos_in_sketch(np.mean(points, axis=0))
            label = 'Tangent' if kind in TANGENCY_SNAPS or kind.startswith('tangent_') else kind
            if kind == 'point_sliding_spline':
                label = 'Point on Spline'
            elif kind == 'point_sliding_ellipse':
                label = 'Point on Ellipse'
            slot_key = tuple(np.round(world, 7))
            slot = badge_slots.get(slot_key, 0)
            badge_slots[slot_key] = slot + 1
            self.history_constraint_labels[index] = world, label
            self.history_constraint_badges.add(index, world, label, slot, ('constraint', index) in selected_targets)
        if self.sketch_display['constraints']:
            self.history_offset_badges.rebuild(feature.parameters.get('offsets', ()), entities,
                                               self.history_segment_actors, offset_names,
                                               {name for name, _ in sketch.corner_edges}, sketch.plane,
                                               badge_slots, selected_targets)
            badge_points = {**{name: actor for actor, name in self.history_mirror_point_actors.items()},
                            **self.history_point_actors}
            self.history_pattern_badges.rebuild(feature.parameters.get('patterns', ()), sketch,
                                                self.history_segment_actors, badge_points, variables,
                                                badge_slots, selected_targets)
        if self.sketch_display['profiles']:
            for profile in sketch.profiles:
                actor = self.plotter.add_mesh(b123d_to_pro_mesh(profile),
                                              color='#c9a67d' if self._sketch_light else '#579bcb', opacity=.15,
                                              pickable=False, reset_camera=False, render=False)
                actor.SetPosition(*(-np.asarray(self.active_normal) * .0002))
                self.history_edit_actors.append(actor)
        if sketch.off_plane_edge_names:
            self.refresh_camera_clipping()
        # Geometry participating in an annotation is highlighted, but not
        # itself added to the selection that Delete would act on.
        related = self._selected_history_annotation_sources()
        for actor in related:
            prop = actor.GetProperty()
            prop.SetColor(*pv.Color(SELECTION_COLOR).float_rgb)
            if actor in self.history_segment_actors:
                prop.SetLineWidth(3)
        self.sketch_annotations_callback(feature)
        if render:
            self.plotter.render()

    def _begin_history_drag(self, extend=False, toggle=True):
        target = self._pick_history_selection(named_only=extend, include_references=True, by_segment=True,
                                              filtered=True, constraints=True)
        if target and target[0] == 'constraint' and target[1] in self.history_constraint_labels:
            self.select_history_constraint(target[1], extend=extend, toggle=extend and toggle)
            return
        if target and target[0] == 'reference':
            if target[1] in self.history_link_actors:
                target = 'link', self.history_link_actors[target[1]][0]
            elif (offset := self._associative_offset_at_actor(target[1])) is not None:
                target = 'offset', offset
            elif (corner := self._associative_corner_at_actor(target[1])) is not None:
                target = 'corner', corner
        self.history_drag_name = target[1] if not extend and target and target[0] in ('point', 'radius') else None
        self.history_drag_start = self.plotter.iren.get_event_position() if self.history_drag_name is not None else None
        if self.history_drag_name is not None:
            from UI.model.sketch_point_drag import SketchPointDrag
            self._point_drag = SketchPointDrag(self, self.history_drag_name)
        hits = [target] if target and target[0] in ('segment', 'entity', 'point', 'link', 'constraint', 'offset', 'corner', 'pattern') else []
        self._apply_history_selection_hits(hits, extend, toggle=extend and toggle)

    def _history_handle_at_cursor(self, named_only=False, excluded=(), cursor=None):
        from UI.model.parametric_sketch import circle_radius_name
        state = self.history_edit_graph.results[self.history_edit_id].constraint_status
        if state is None:
            return None
        cursor = np.asarray(self.plotter.iren.get_event_position() if cursor is None else cursor, dtype=float)
        renderer = self.plotter.renderer
        nearest, best = None, 12.0
        for name, actor in self.history_point_actors.items():
            if name in excluded or not actor.GetVisibility():
                continue
            if isinstance(name, tuple):
                if named_only:
                    continue
                point = state.points[name[2]] + np.array([state.radii[circle_radius_name(name[1])], 0.])
            else:
                point = state.points[name]
            world = self.get_global_pos_in_sketch(point)
            renderer.SetWorldPoint(float(world[0]), float(world[1]), float(world[2]), 1.)
            renderer.WorldToDisplay()
            display = renderer.GetDisplayPoint()
            if not 0 <= display[2] <= 1: continue
            distance = float(np.linalg.norm(np.asarray(display[:2]) - cursor))
            if distance <= best:
                nearest, best = name, distance
        return nearest

    def cancel_history_drag(self, *, render=True):
        drag, self._point_drag = self._point_drag, None
        self.history_drag_name = self.history_drag_start = None
        if drag is None:
            return False
        drag.restore()
        if render:
            self.plotter.render()
        return True

    def _preview_history_drag(self, *args):
        drag = self._point_drag
        if drag is None:
            return
        from OCP.Standard import Standard_Failure
        if not drag.current():
            self.cancel_history_drag()
            return
        try:
            drag.preview()
        except (ValueError, RuntimeError, Standard_Failure, KeyError):
            drag.restore()
        self.plotter.render()

    def _screen_to_sketch_plane(self):
        return self._screen_to_drawing_plane(self.active_center, self.active_normal)

    def _screen_to_drawing_plane(self, origin, normal, *, cursor=None):
        x, y = self.plotter.iren.get_event_position() if cursor is None else cursor
        renderer = self.plotter.renderer
        points = []
        for depth in (0., 1.):
            renderer.SetDisplayPoint(x, y, depth)
            renderer.DisplayToWorld()
            world = np.asarray(renderer.GetWorldPoint(), dtype=float)
            if abs(world[3]) < 1e-12: raise ValueError('Cannot project pointer to the sketch plane.')
            points.append(world[:3] / world[3])
        direction = points[1] - points[0]
        denominator = float(np.dot(direction, normal))
        magnitude = float(np.linalg.norm(direction) * np.linalg.norm(normal))
        if not np.isfinite(magnitude) or magnitude <= 1.e-12 or abs(denominator) <= 1.e-6 * magnitude:
            raise ValueError('View is parallel to the sketch plane.')
        position = points[0] + direction * (np.dot(origin - points[0], normal) / denominator)
        if not np.all(np.isfinite(position)):
            raise ValueError('Cannot project pointer to the sketch plane.')
        return position

    def _finish_history_drag(self, *args):
        if self.interaction_locked and self.operation_scene_release is not None:
            self.operation_scene_release()
            return
        if getattr(self.sketch_modifier, 'command', None) in ('fit_tangent', 'fit_curvature', 'conic_rho', 'offset_edit', 'sketch_pattern', 'sketch_move'):
            self.sketch_modifier.release()
            return
        drag, start = self._point_drag, self.history_drag_start
        if drag is None:
            return
        name = drag.name
        self.cancel_history_drag(render=False)
        try:
            cursor = self.plotter.iren.get_event_position()
            if not drag.current() or np.linalg.norm(np.subtract(cursor, start)) < 3:
                self.plotter.render()
                return
            position = drag.position(cursor)
            if np.linalg.norm(position - drag.original) <= 1e-8:
                self.plotter.render()
                return
            if isinstance(name, tuple):
                from UI.model.sketch_drag import set_circle_radius
                center = self.history_edit_graph.results[self.history_edit_id].constraint_status.points[name[2]]
                self.history_edit_graph = set_circle_radius(self.history_edit_graph, self.history_edit_id, name[1],
                                                            float(np.linalg.norm(position - center)))
                self.render_history_sketch()
                self.status_callback('Circle radius updated. Finish the sketch to apply.')
            elif drag.projector is None:
                self.move_history_point(name, position)
            else:
                from UI.model.sketch_drag import move_sketch_point
                graph, sketch_id = self.history_edit_graph, self.history_edit_id
                candidate = move_sketch_point(graph, sketch_id, name, position)
                self.record_sketch_constraint_change(candidate)
                self.history_edit_graph = candidate
                self.render_history_sketch()
                self.sketch_activity_callback()
                self.status_callback('Point moved along the curve.')
        except Exception as exc:
            self.plotter.render()
            self.status_callback(str(exc))

    def move_history_point(self, name, position):
        from UI.model.feature_graph import RebuildError
        from UI.model.sketch_drag import move_sketch_point
        from UI.model.thin_tangent_chain import ThinChainChanged

        graph, sketch_id = self.history_edit_graph, self.history_edit_id
        try:
            candidate = move_sketch_point(graph, sketch_id, name, position)
        except RebuildError as problem:
            review = getattr(self, 'thin_chain_sketch_review', None)
            if review is None or not isinstance(problem.__cause__, ThinChainChanged):
                raise
            # The point solver probes a temporary fixed constraint. Review
            # only the actual lasting edit, never that temporary constraint.
            step = next(i for i, feature in enumerate(graph.features) if feature.id == sketch_id)
            source_only = FeatureGraph(graph.features[:step + 1], graph.parameters, previous=graph)
            solved = move_sketch_point(source_only, sketch_id, name, position)
            try:
                candidate = graph.replacing(solved.features[-1])
            except RebuildError as proposal:
                if not isinstance(proposal.__cause__, ThinChainChanged):
                    raise
                if (actor := self.history_point_actors.get(name)) is not None:
                    actor.SetPosition(0, 0, 0)
                if review(proposal):
                    return
                raise
        self.history_edit_graph = candidate
        self.render_history_sketch()
        self.status_callback('Sketch point updated. Finish the sketch to apply.')

    def merged_history_graph(self, *, draft=None):
        from copy import deepcopy
        from UI.model.sketch_capture import capture_sketch
        from UI.model.parametric_sketch import circle_radius_name
        feature_id = self.history_edit_id
        candidate = FeatureGraph.from_data(self.history_edit_graph.to_data(), previous=self.history_edit_graph)
        if draft is None:
            draft = self.get_current_sketch_data()
        aliases = {}
        new = capture_sketch(draft, self.active_center, self.u_axis, self.v_axis, point_aliases=aliases)
        if new['points'] or new['entities'] or new['constraints']:
            feature = next(item for item in candidate.features if item.id == feature_id)
            params = deepcopy(feature.parameters)
            points = params.setdefault('points', {})
            mapping = {}
            for name in new['points']:
                number = 1
                while f'N{number}_{name}' in points: number += 1
                mapping[name] = f'N{number}_{name}'
            entity_offset = len(params['entities'])
            new_circle_radii = {}
            for index, entity in enumerate(new['entities']):
                if entity['type'] == 'circle':
                    new_circle_radii[entity['center']] = circle_radius_name(entity_offset + index)
                    mapping[circle_radius_name(index)] = circle_radius_name(entity_offset + index)
            def remap(value):
                if isinstance(value, str): return mapping.get(value, value)
                if isinstance(value, (tuple, list)): return [remap(item) for item in value]
                return value
            mapping.update({alias: mapping[corner] for alias, corner in aliases.items()})
            points.update({mapping[name]: point for name, point in new['points'].items()})
            state = candidate.results[feature_id].constraint_status
            old_points = state.points if state is not None else {}
            local_constraints = tuple(line_placement_constraints(draft))
            external_constraints = tuple(line_placement_constraints(draft, history=True))
            external_arc_constraints = tuple(arc_placement_constraints(draft, history=True))
            from UI.model.sketch_conic_snap import conic_placement_constraints
            local_conic_constraints = tuple(conic_placement_constraints(draft, entities=new['entities']))
            external_conic_constraints = tuple(conic_placement_constraints(
                draft, history=True, entities=new['entities'], offset=entity_offset))
            placements = (*local_constraints, *external_constraints)
            snapped_names = {constraint.entities[0] for constraint in placements if constraint.kind in POINT_SNAPS}
            snapped_names.update(constraint.entities[2] for constraint in placements if constraint.kind in TANGENCY_SNAPS)
            for constraint in (*arc_placement_constraints(draft), *external_arc_constraints,
                               *local_conic_constraints, *external_conic_constraints):
                if constraint.kind == 'coincident':
                    snapped_names.add(constraint.entities[0])
                elif constraint.kind in ('tangent_arc_arc', 'tangent_spline_arc'):
                    snapped_names.add(constraint.entities[1])
            snapped_names.update(constraint['entities'][0] for constraint in new['constraints']
                                 if constraint['kind']=='coincident_origin')
            snapped_names.update(aliases.get(name, name) for name in tuple(snapped_names))
            from UI.model.sketch_line_snap import line_point_name
            free_names = {line_point_name(index, point) for index, tool in enumerate(draft['sketch_func'])
                          for point in getattr(tool, 'free_placements', ())}
            for name, point in new['points'].items():
                if name in snapped_names or name in free_names:
                    continue
                matching = [old for old, position in old_points.items() if np.linalg.norm(np.asarray(point)-position) < 1e-7]
                if matching:
                    params.setdefault('constraints', []).append({'kind':'coincident', 'entities':[mapping[name], sorted(matching)[0]]})
            for entity in new['entities']:
                entity = deepcopy(entity)
                if 'points' in entity: entity['points'] = remap(entity['points'])
                if 'center' in entity: entity['center'] = remap(entity['center'])
                params['entities'].append(entity)
            for constraint in new['constraints']:
                constraint = deepcopy(constraint); constraint['entities'] = remap(constraint['entities'])
                if constraint['kind'] == 'tangent_spline_arc' and constraint['entities'][0][0] == '@nurbs':
                    constraint['entities'][0][1] += entity_offset
                params.setdefault('constraints', []).append(constraint)
            def append_external(constraint, existing):
                refs = [remap(ref) for ref in constraint.entities]
                for index in existing:
                    ref = constraint.entities[index]
                    refs[index] = list(ref) if isinstance(ref, tuple) else ref
                params.setdefault('constraints', []).append({
                    'kind': constraint.kind, 'entities': refs,
                })

            for constraint in external_constraints:
                append_external(constraint, (1,))
            arc_source_refs = {'coincident': (1,), 'tangent_line_arc': (0,), 'tangent_arc_arc': (2, 3)}
            for constraint in external_arc_constraints:
                append_external(constraint, arc_source_refs[constraint.kind])
            conic_source_refs = {'coincident': (1,), 'collinear': (0,), 'tangent_spline_arc': (2, 3)}
            for constraint in external_conic_constraints:
                append_external(constraint, conic_source_refs[constraint.kind])
            for index, tool in enumerate(draft['sketch_func']):
                refs = getattr(tool, 'tangent_lines', ())
                if refs:
                    center = circle_center_name(index)
                    circle = [mapping[center], new_circle_radii[center]]
                    params.setdefault('constraints', []).extend({
                        'kind': 'tangent_line_circle', 'entities': [list(reference.names), circle.copy()]
                    } for reference in refs)
            candidate.edit(feature_id, parameters=params)
        return candidate

    def flush_history_tools(self, *, candidate=None):
        if candidate is None:
            candidate = self.merged_history_graph()
        sketch = self.get_current_sketch_data()
        self._record_drawings(sketch, candidate)
        for actor in self.sketch_edge_actors: self.plotter.remove_actor(actor, render=False)
        self.sketch_edge_actors = []
        for tool in sketch['sketch_func']:
            for actor in tool.render_obj['points']: self.plotter.remove_actor(actor, render=False)
        sketch['sketch_func'] = []
        sketch.pop('constraints', None)
        sketch.pop('constraint_known_points', None)
        if self.constraint_glyph_actor is not None:
            self.plotter.remove_actor(self.constraint_glyph_actor, render=False)
            self.constraint_glyph_actor = None
        self._history_edit_graph = candidate
        self._sketch_baseline = candidate.to_data()
        self.render_history_sketch()

    def _remove_insert_sketch_reference(self):
        if self._insert_sketch_body is not None:
            self.plotter.remove_actor(self._insert_sketch_body, render=False)
            self._insert_sketch_body = None

    def finish_history_sketch(self, candidate=None):
        if self._auto_projected_source is not None:
            source, before = self._auto_projected_source
            if self.parametric_graph is not source or source.to_data() != before:
                raise ValueError('The model changed after automatic projection. Cancel and restart the sketch.')
        self.stop_sketch_modifier()
        feature_id = self.history_edit_id
        if candidate is None:
            candidate = self.merged_history_graph()
        self.install_parametric_graph(candidate, allow_empty=True, component_sketch=feature_id,
                                      insert_at=self._insert_sketch_step)
        self._insert_sketch_step = None
        self._auto_projected_source = None
        self._remove_insert_sketch_reference()
        self._sketch_hidden_body = None
        self.sketch_link_preselection.clear()
        self.clear_history_sketch_actors()
        for actor in self.sketch_edge_actors: self.plotter.remove_actor(actor, render=False)
        self.sketch_edge_actors = []
        for tool in self.get_current_sketch_data()['sketch_func']:
            for actor in tool.render_obj['points']: self.plotter.remove_actor(actor, render=False)
        self.plotter.remove_actor('sketch_grid')
        if self.constraint_glyph_actor is not None:
            self.plotter.remove_actor(self.constraint_glyph_actor); self.constraint_glyph_actor = None
        self.plotter.disable_picking()
        self.sketch_editing = False
        self.pending_sketch = False
        self.history_edit_id = self.history_edit_graph = None
        self.sketch_annotations_callback(None)
        self._constraint_changes.clear()
        self._constraint_redos.clear()
        self._history_snap_cache = None
        self.history_selection = None
        self.history_origin_is_new = False
        self.history_drag_name = self.history_drag_start = None
        self.sketchs_data.pop(self.activated_sketch_id, None)
        self.activated_sketch_id = None
        self.show_parametric_profiles(feature_id)

    def cancel_history_sketch(self):
        if not self.sketch_editing:
            return False
        self.stop_sketch_modifier()
        self.sketch_link_preselection.clear()
        feature_id = self.history_edit_id
        was_new = self.history_origin_is_new
        self._remove_insert_sketch_reference()
        self.clear_history_sketch_actors()
        self.plotter.remove_actor('sketch_grid')
        if self.constraint_glyph_actor is not None:
            self.plotter.remove_actor(self.constraint_glyph_actor, render=False)
            self.constraint_glyph_actor = None
        for actor in self.sketch_edge_actors: self.plotter.remove_actor(actor, render=False)
        self.sketch_edge_actors = []
        for tool in self.get_current_sketch_data()['sketch_func']:
            for actor in tool.render_obj['points']: self.plotter.remove_actor(actor, render=False)
        self.plotter.disable_picking()
        self.sketchs_data.pop(self.activated_sketch_id, None)
        self.activated_sketch_id = None
        self.sketch_plane_support = self.sketch_plane_surface_witness = None
        self._auto_projected_source = None
        self.sketch_editing = self.pending_sketch = False
        self.history_edit_id = self.history_edit_graph = self.history_drag_name = self.history_drag_start = None
        self._insert_sketch_step = None
        self.sketch_annotations_callback(None)
        self._constraint_changes.clear()
        self._constraint_redos.clear()
        self._history_snap_cache = None
        self.history_selection = None
        self.history_origin_is_new = False
        if self._sketch_hidden_body is not None:
            body, visible = self._sketch_hidden_body
            if body is self.plotter.actors.get('main_part'):
                body.SetVisibility(visible)
            self._sketch_hidden_body = None
        if feature_id is not None and not was_new:
            self.show_parametric_profiles(feature_id)
        self.plotter.render()
        self.status_callback('Sketch edits cancelled.')
        return True

    def show_parametric_profiles(self, feature_id, append=False):
        self.clear_scene_hover(render=False)
        sketch = self.parametric_graph.results.get(feature_id)
        if sketch is None or not hasattr(sketch, 'profiles'):
            raise ValueError('The parametric sketch is unavailable.')
        existing = {}
        if not append:
            self.project_selection.clear()
            for profile in self.profiles:
                self.plotter.remove_actor(profile['name'])
            self.profiles, self.selected_profile_index = [], None
            self.selected_profile_indices.clear()
            self._clear_sketch_spatial_actors()
        else:
            existing = {profile['profile_index']: self.plotter.actors.get(profile['name'])
                        for profile in self.profiles if profile.get('sketch_id') == feature_id}
            for actor in (*existing.values(), *self.sketch_spatial_by_feature.get(feature_id, ())):
                if actor is not None:
                    self.object_visibility.set(actor, "sketch", True)
        self.active_normal = np.asarray(tuple(sketch.plane.z_dir), dtype=float)
        self.active_center = np.asarray(tuple(sketch.plane.origin), dtype=float)
        self.u_axis = np.asarray(tuple(sketch.plane.x_dir), dtype=float)
        self.v_axis = np.asarray(tuple(sketch.plane.y_dir), dtype=float)
        self.parametric_sketch_id = feature_id
        for index, face in enumerate(sketch.profiles):
            if index in existing:
                continue
            name = f'parametric_profile_{feature_id}_{index}'
            actor = self.plotter.add_mesh(b123d_to_pro_mesh(face), color='#3498db', opacity=.45,
                                          name=name, pickable=True, reset_camera=False, render=False)
            actor.SetPosition(*(self.active_normal * 1e-4))
            self.object_visibility.set(actor, "sketch", True)
            self.profiles.append({'name':name, 'face':face, 'sketch_id':feature_id, 'profile_index':index})
        if feature_id not in self.sketch_spatial_by_feature:
            self._show_sketch_spatial_geometry(feature_id, sketch)
        self.refresh_camera_clipping()
        self.plotter.render()
        if not append:
            self.timeline_callback()
        return self.profiles

    def _clear_sketch_spatial_actors(self):
        self.clear_scene_hover(render=False)
        for actor in self.sketch_spatial_actors:
            self.selected_scene_actors.pop(actor, None)
            self.plotter.remove_actor(actor, render=False)
        self.sketch_spatial_actors.clear()
        self.sketch_point_actors.clear()
        self.sketch_curve_sources.clear()
        self.sketch_spatial_by_feature.clear()
        self.sync_timeline_geometry_visibility()

    def _show_sketch_spatial_geometry(self, feature_id, sketch):
        edges = projectable_sketch_curves(sketch)
        points = [tuple(point) for point in (*getattr(sketch, 'linked_points', ()), *getattr(sketch, 'detached_points', ()))]
        points.extend(getattr(sketch, 'spatial_points', ()))
        points.extend(getattr(sketch, 'inline_spatial_points', ()))
        points.extend(tuple(point) for _, point in (*getattr(sketch, 'mirror_points', ()), *getattr(sketch, 'pattern_points', ())))
        if getattr(sketch, 'constraint_status', None) is not None:
            points.extend(tuple(sketch.plane.from_local_coords((*point, 0.)))
                          for point in sketch.constraint_status.points.values())
        if not edges and not points:
            return
        actors = []
        issues = self.parametric_graph.link_issues.get(feature_id, {})
        for index, (name, edge) in enumerate(edges):
            name = name.removeprefix('derived:')
            color = '#a35a00' if name.partition(':')[0] in issues else '#087f84'
            if name in getattr(sketch, 'mirror_construction_edges', ()) or name in getattr(sketch, 'pattern_construction_edges', ()):
                color = '#43889d'
            actor = self.draw_sketch_edge(edge, color, 3)
            actors.append(actor)
            self.sketch_curve_sources[actor] = feature_id, index
        for point in dict.fromkeys(points):
            actor = self.plotter.add_mesh(
                pv.PolyData(np.asarray([point])), color='#087f84', point_size=10,
                pickable=True, reset_camera=False, render=False)
            actors.append(actor)
            self.sketch_point_actors.append(actor)
        for actor in actors:
            self.object_visibility.set(actor, "sketch", True)
        self.sketch_spatial_by_feature[feature_id] = actors
        self.sketch_spatial_actors.extend(actors)

    def show_browser_sketch(self, identity, *, legacy=False):
        if not legacy:
            sketch = self.parametric_graph.results.get(identity)
            if hasattr(sketch, 'profiles'):
                self.show_parametric_profiles(identity, append=True)
                return
            if identity not in self.sketch_spatial_by_feature:
                self._show_sketch_spatial_geometry(identity, sketch)
        elif identity not in self.sketch_spatial_by_feature:
            sketch = self.sketchs_data[identity]
            edges = sketch_edges(sketch['sketch_func'], sketch.get('normal', self.active_normal))
            actors = [self.draw_sketch_edge(edge, '#087f84', 3) for edge in edges]
            if actors:
                self.sketch_spatial_by_feature[identity] = actors
                self.sketch_spatial_actors.extend(actors)
        for actor in self.sketch_spatial_by_feature.get(identity, ()):
            self.object_visibility.set(actor, "sketch", True)
        for profile in self.profiles:
            if legacy and profile.get('legacy_sketch_id') == identity:
                actor = self.plotter.actors.get(profile['name'])
                if actor is not None:
                    self.object_visibility.set(actor, "sketch", True)
        self.refresh_camera_clipping()

    def selected_sketch_operation_inputs(self):
        profiles = []
        for index in self.selected_profile_indices:
            profile = self.profiles[index]
            actor = self.plotter.actors.get(profile['name'])
            if profile.get('sketch_id') and actor is not None and actor.GetVisibility():
                profiles.append((profile['sketch_id'], profile['profile_index']))
        curves = []
        sources = {}
        for actor in self.selected_scene_actors:
            if actor not in self.sketch_curve_sources or not actor.GetVisibility():
                continue
            source_id, index = self.sketch_curve_sources[actor]
            if source_id not in sources:
                sources[source_id] = projectable_sketch_curves(self.parametric_graph.results.get(source_id))
            if 0 <= index < len(sources[source_id]):
                curves.append((source_id, sources[source_id][index][0]))
        return profiles, list(dict.fromkeys(curves))

    def create_offset_plane(self, base, offset, origin=None, normal=None, *, label=None, identity=None):
        normals = {"XY": (0, 0, 1), "XZ": (0, 1, 0), "YZ": (1, 0, 0)}
        if not np.isfinite(offset):
            raise ValueError("Offset must be finite.")
        if base in normals:
            normal = np.asarray(normals[base], dtype=float)
            origin = np.zeros(3)
        elif base == "face":
            origin = np.asarray(origin, dtype=float)
            normal = np.asarray(normal, dtype=float)
            if (origin.shape != (3,) or normal.shape != (3,) or
                    not np.all(np.isfinite(origin)) or not np.all(np.isfinite(normal)) or
                    np.linalg.norm(normal) < 1e-9):
                raise ValueError("Choose a valid planar face.")
            normal = normal / np.linalg.norm(normal)
        else:
            raise ValueError("Choose a valid base plane.")
        center = origin + normal * float(offset)
        identity = identity or secrets.token_hex(8)
        name = f'construction_plane_{identity}'
        mesh = self._datum_mesh(center, normal)
        actor = self.plotter.add_mesh(mesh, color="#d8a24a", opacity=0.3, name=name,
                                      pickable=True, reset_camera=False, render=False)
        live = ('construction', name) not in self.removed_project_objects
        self.set_construction_actor_visible(actor, live)
        plane = {"name": name, "id": identity, "base": base, "offset": float(offset)}
        if label is not None:
            plane['label'] = label
        if base == "face":
            plane.update(origin=origin.tolist(), normal=normal.tolist())
        self.construction_planes.append(plane)
        self.refresh_camera_clipping()
        self.plotter.render()
        self.status_callback(f"Created offset plane at distance {offset:g}.")
        self.timeline_callback()
        return plane

    def create_plane_from_selected_face(self, offset):
        if self.current_part is None or self.selected_face_id < 0:
            raise ValueError("Select a planar face of the solid first.")
        faces = list(self.current_part.faces())
        if self.selected_face_id >= len(faces):
            raise ValueError("The selected face is no longer available.")
        face = faces[self.selected_face_id]
        if face.geom_type != cad_core.GeomType.PLANE:
            raise ValueError("Select a planar face; curved faces are not supported.")
        return self.create_offset_plane("face", offset, tuple(face.center()), tuple(face.normal_at()))

    def set_construction_actor_visible(self, actor, visible):
        self.object_visibility.set(actor, 'construction', visible)
        actor.SetPickable(visible)

    def _begin_sketch_plane_visibility(self):
        # Don't turn temporary planes into persistent Browser eyes.
        self._temporary_origin_planes = not self.start_helper_planes
        if self._temporary_origin_planes:
            self.show_origin_planes(visible=False, render=False)
        actors = self.plotter.actors
        planes = [actors.get(name) for name in self.start_helper_planes]
        planes.extend(actors.get(plane['name']) for plane in self.construction_planes
                      if ('construction', plane['name']) not in self.removed_project_objects)
        if self.parametric_graph is not None:
            planes.extend(actors.get(self.datum_actor_name(key)) for key in self.visible_datum_planes
                          if isinstance(self.parametric_graph.results.get(key), cad_core.Plane))
        for actor in planes:
            if actor is not None:
                actor.SetPickable(True)
        self.object_visibility.reveal('plane-selection', planes)
        self.refresh_camera_clipping()
        self.plotter.render()

    def _end_sketch_plane_visibility(self):
        self.object_visibility.reveal('plane-selection')
        if self._temporary_origin_planes:
            self._clear_origin_planes()
            self._temporary_origin_planes = False
        for plane in self.construction_planes:
            actor = self.plotter.actors.get(plane['name'])
            if actor is not None:
                actor.SetPickable(self.object_visibility.intent(actor))
        self.clear_scene_hover(render=False)
        self.refresh_camera_clipping()

    def set_hidden_object_categories(self, hidden):
        changed = self.object_visibility.set_hidden(hidden)
        if not changed or self.plotter is None:
            return
        self.datum_plane_labels.sync()
        self.sync_timeline_geometry_visibility()
        suppressed = changed & self.object_visibility.hidden
        if suppressed:
            self.clear_scene_hover(render=False)
            selection = self.project_selection
            for key, outline in list(selection.outlines.items()):
                if project_object_category(self, key) in suppressed:
                    self.highlight_renderer.RemoveActor(outline)
                    del selection.outlines[key]
            for actor, color in list(self.selected_scene_actors.items()):
                if self.object_visibility.category_of(actor) in suppressed and not actor.GetVisibility():
                    actor.GetProperty().SetColor(*color)
                    del self.selected_scene_actors[actor]
            if 'sketch' in suppressed and self.selected_profile_indices:
                actors = self.plotter.actors
                self.selected_profile_indices = [
                    value for value in self.selected_profile_indices
                    if (actor := actors.get(self.profiles[value]['name'])) is not None
                    and actor.GetVisibility()
                ]
                self._refresh_profile_selection()
            selection.changed()
        self.refresh_camera_clipping()

    def set_construction_planes_visible(self, visible):
        if not visible:
            self.clear_scene_hover(render=False)
        for plane in self.construction_planes:
            actor = self.plotter.actors.get(plane["name"])
            if actor is not None:
                shown = visible and ('construction', plane['name']) not in self.removed_project_objects
                self.set_construction_actor_visible(actor, shown)

    @staticmethod
    def _removed_snapshot_object(entry):
        params = entry['parameters']
        kind = params.get('Browser object')
        identity = params.get('Object ID')
        if (kind == 'construction' and isinstance(identity, str)
                or kind == 'legacy_sketch' and type(identity) is int):
            return (kind, identity), params.get('Was visible') is True
        return None

    def sync_project_removals(self):
        graph = self.parametric_graph
        if graph is not None:
            removed = {('construction', feature.parameters['name']): feature.parameters['visible']
                       for feature in graph.features if feature.kind == 'remove_construction_plane' and not feature.suppressed}
        else:
            removed = dict(data for entry in self.timeline.entries[:self.timeline.cursor]
                           if (data := self._removed_snapshot_object(entry)) is not None)
        for key in self.removed_project_objects.keys() | removed.keys():
            kind, identity = key
            visible = key not in removed and self.removed_project_objects[key]
            if kind == 'construction':
                actor = self.plotter.actors.get(identity)
                if actor is not None:
                    self.set_construction_actor_visible(actor, visible)
            elif identity in self.sketchs_data:
                if visible:
                    self.show_browser_sketch(identity, legacy=True)
                else:
                    for actor in self.sketch_spatial_by_feature.get(identity, ()):
                        self.object_visibility.set(actor, "sketch", False)
                    for profile in self.profiles:
                        if profile.get('legacy_sketch_id') == identity:
                            actor = self.plotter.actors.get(profile['name'])
                            if actor is not None:
                                self.object_visibility.set(actor, "sketch", False)
        changed = self.removed_project_objects != removed
        self.removed_project_objects = removed
        return changed

    def delete_auxiliary_project_object(self, key, visible):
        kind, identity = key
        self.clear_scene_selection(render=False)
        if self.parametric_graph is not None:
            graph = self.parametric_graph
            deletion = Feature.create('Delete plane', 'remove_construction_plane', {'name': identity, 'visible': visible})
            self.install_parametric_graph(FeatureGraph([*graph.features, deletion], graph.parameters,
                                                      previous=graph), allow_empty=True)
        else:
            self.undo_stack.append(self.current_part)
            self.redo_stack.clear()
            self.legacy_migration_redo = None
            self.timeline.append('Delete plane' if kind == 'construction' else 'Delete sketch',
                                 {'Browser object': kind, 'Object ID': identity, 'Was visible': visible})
            self.sync_project_removals()
            self.timeline_callback()
            self.plotter.render()

    def clear_construction_planes(self):
        for plane in self.construction_planes:
            self.selected_scene_actors.pop(self.plotter.actors.get(plane['name']), None)
            self.plotter.remove_actor(plane["name"])
        self.construction_planes = []
        for feature_id in tuple(self.visible_datum_planes):
            self.set_datum_plane_visible(feature_id, False)

    @staticmethod
    def datum_actor_name(feature_id):
        return f'datum_plane_{feature_id}'

    def project_plane_names(self):
        names = {('origin', axis): f'helper_{axis}' for axis in ORIGIN_NORMALS}
        names.update({('construction', plane['name']): plane['name'] for plane in self.construction_planes})
        names.update({('datum', feature_id): self.datum_actor_name(feature_id) for feature_id in self.visible_datum_planes})
        return names

    def project_plane_mesh(self, key):
        kind, identity = key
        if kind == 'origin':
            return self._origin_plane_mesh(identity)
        if kind == 'datum' and self.parametric_graph is not None:
            from UI.model.construction_size import fitted_axis_mesh, fitted_plane_mesh

            plane = self.parametric_graph.results.get(identity)
            feature = self.parametric_graph.feature_step(identity)
            from UI.model.joint_origin import JointOrigin, live_joint_frame
            if isinstance(plane, JointOrigin):
                frame = live_joint_frame(self.parametric_graph, identity)
                if frame is None:
                    return None
                origin = np.asarray(tuple(frame.origin))
                size = 8.
                points = np.asarray([origin, *(origin + size * np.asarray(tuple(axis))
                                               for axis in (frame.x_dir, frame.y_dir, frame.z_dir))])
                mesh = pv.PolyData(points, lines=np.asarray([2, 0, 1, 2, 0, 2, 2, 0, 3]))
                mesh.cell_data['joint_axes'] = np.asarray([[228, 78, 72], [53, 173, 92], [70, 136, 239]], dtype=np.uint8)
                return mesh
            if isinstance(plane, cad_core.Plane) and self.parametric_graph.construction_method(identity) == 'user_coordinate_system':
                origin = np.asarray(tuple(plane.origin))
                points = np.asarray([origin, *(origin + 8. * np.asarray(tuple(axis))
                                               for axis in (plane.x_dir, plane.y_dir, plane.z_dir))])
                mesh = pv.PolyData(points, lines=np.asarray([2, 0, 1, 2, 0, 2, 2, 0, 3]))
                mesh.cell_data['joint_axes'] = np.asarray([[228, 78, 72], [53, 173, 92], [70, 136, 239]], dtype=np.uint8)
                return mesh
            if isinstance(plane, cad_core.Plane):
                return fitted_plane_mesh(self.parametric_graph, feature, plane)
            if isinstance(plane, cad_core.Axis):
                length = max(10., self.current_part.bounding_box().diagonal / 4) if self.current_part is not None else 10.
                return fitted_axis_mesh(self.parametric_graph, feature, plane, length)
            if isinstance(plane, cad_core.Vector):
                return pv.PolyData(np.asarray([tuple(plane)]))
        if kind == 'construction':
            actor = self.plotter.actors.get(identity)
            if actor is not None:
                return pv.wrap(actor.GetMapper().GetInput())
        return None

    @staticmethod
    def _datum_mesh(center=(0, 0, 0), direction=(0, 0, 1)):
        return pv.Plane(center=center, direction=direction, i_size=20, j_size=20,
                        i_resolution=1, j_resolution=1)

    @staticmethod
    def _origin_plane_mesh(name):
        normal = ORIGIN_NORMALS[name]
        center = tuple(0. if axis else ORIGIN_PLANE_GAP + ORIGIN_PLANE_SIZE / 2 for axis in normal)
        return pv.Plane(center=center, direction=normal, i_size=ORIGIN_PLANE_SIZE,
                        j_size=ORIGIN_PLANE_SIZE, i_resolution=1, j_resolution=1)

    def shared_datum_labels(self):
        return self.datum_plane_labels.mirror_records(self.datum_actor_name)

    def set_datum_plane_visible(self, feature_id, visible):
        name = self.datum_actor_name(feature_id)
        actor = self.plotter.actors.get(name)
        from UI.model.construction_display import ExtentFrame, extend_datum_actor, forget_datum_actor

        if not visible:
            forget_datum_actor(actor)
            self.visible_datum_planes.discard(feature_id)
            self.datum_plane_labels.remove(feature_id)
            self.selected_scene_actors.pop(actor, None)
            self.plotter.remove_actor(name, render=False)
        elif actor is None:
            from UI.model.joint_origin import JointOrigin
            geometry = self.parametric_graph.results.get(feature_id) if self.parametric_graph is not None else None
            joint = isinstance(geometry, JointOrigin)
            user_frame = isinstance(geometry, cad_core.Plane) and (
                self.parametric_graph.construction_method(feature_id) == 'user_coordinate_system')
            if joint or (self.parametric_graph is not None and
                         self.parametric_graph.construction_method(feature_id) in
                         ('construction_pattern_instance', 'construction_mirror_instance')):
                # Preserve visibility intent while the recorded datum is unavailable.
                self.visible_datum_planes.add(feature_id)
            mesh = self.project_plane_mesh(('datum', feature_id))
            if mesh is not None:
                style = {'scalars': 'joint_axes', 'rgb': True, 'lighting': False} if joint or user_frame else {'color': '#d8a24a'}
                actor = self.plotter.add_mesh(mesh, opacity=.3 if isinstance(geometry, cad_core.Plane) and not user_frame else 1.,
                                              line_width=3, point_size=10, name=name, pickable=True,
                                              reset_camera=False, render=False, **style)
                self.object_visibility.set(actor, 'joint_origin' if joint else 'construction', True)
                self.visible_datum_planes.add(feature_id)
                if isinstance(geometry, cad_core.Plane) and (label := self.parametric_graph.feature_name(feature_id)):
                    center = np.asarray(mesh.center)
                    anchor = center + .65 * (mesh.points[-1] - center)
                    self.datum_plane_labels.add(self.plotter.renderer, feature_id, label, anchor, actor)
                if not user_frame and isinstance(geometry, (cad_core.Plane, cad_core.Axis)):
                    if self.parametric_graph.datum_display_mode(feature_id) == 'extended':
                        frame = ExtentFrame.from_datum(geometry)
                        def move_label(points):
                            self.datum_plane_labels.anchor_extended(feature_id, frame, points)
                        extend_datum_actor(actor, self.plotter.renderer, frame,
                                           move_label if isinstance(geometry, cad_core.Plane) else None)

    def show_origin_planes(self, *, visible=True, render=True):
        """Draw the three selectable datum planes with visible borders."""
        self._clear_origin_planes()
        overlay = self._viewport_overlay_renderer()
        near_plane = vtk.vtkPlane()

        def update_near_plane(renderer, _event):
            camera = renderer.GetActiveCamera()
            normal = np.asarray(camera.GetDirectionOfProjection())
            near = camera.GetClippingRange()[0]
            near_plane.SetNormal(*normal)
            near_plane.SetOrigin(*(np.asarray(camera.GetPosition()) + near * normal))

        self.origin_outline_observer = overlay.AddObserver('StartEvent', update_near_plane)
        coordinates = vtk.vtkCoordinate()
        coordinates.SetCoordinateSystemToWorld()
        for name in ORIGIN_NORMALS:
            mesh = self._origin_plane_mesh(name)
            actor_name = f"helper_{name}"
            fill = self.plotter.add_mesh(mesh, color='#f3bf62', opacity=.35, lighting=False,
                                         name=actor_name, label=name, render=False, reset_camera=False)
            border = mesh.extract_feature_edges(boundary_edges=True, feature_edges=False,
                                                manifold_edges=False, non_manifold_edges=False)
            # Project the clipped lines into the viewport's foreground. A 3D
            # line can still fail depth testing on some rendering paths.
            clip = vtk.vtkClipPolyData()
            clip.SetInputData(border)
            clip.SetClipFunction(near_plane)
            mapper = vtk.vtkPolyDataMapper2D()
            mapper.SetInputConnection(clip.GetOutputPort())
            mapper.SetTransformCoordinate(coordinates)
            mapper.TransformCoordinateUseDoubleOn()
            outline = vtk.vtkActor2D()
            outline.SetMapper(mapper)
            outline.PickableOff()
            outline.UseBoundsOff()
            prop = outline.GetProperty()
            prop.SetColor(*pv.Color('#d7a24a').float_rgb)
            prop.SetDisplayLocationToForeground()
            prop.SetLineWidth(1.5)
            overlay.AddActor(outline)
            self.start_helper_planes.append(actor_name)
            self.origin_plane_outlines[actor_name] = outline
            fill.AddObserver('ModifiedEvent', lambda actor, _event, outline=outline:
                             outline.SetVisibility(actor.GetVisibility()))
            self.object_visibility.set(fill, "origin", visible)
        self.refresh_camera_clipping()
        if render:
            self.plotter.render()

    def _clear_origin_planes(self):
        self.clear_scene_hover(render=False)
        if self.origin_outline_observer is not None:
            overlay = self._viewport_overlay_renderer()
            overlay.RemoveObserver(self.origin_outline_observer)
            self.origin_outline_observer = None
            for outline in self.origin_plane_outlines.values():
                overlay.RemoveActor(outline)
            self.origin_plane_outlines.clear()
        for name in self.start_helper_planes:
            self.selected_scene_actors.pop(self.plotter.actors.get(name), None)
            self.plotter.remove_actor(name, render=False)
        self.start_helper_planes.clear()

    def on_plane_selected(self, picked_mesh):
        if picked_mesh is None:
            return
        bounds = picked_mesh.bounds
        center = np.array([(bounds.x_max + bounds.x_min) / 2,
                           (bounds.y_max + bounds.y_min) / 2,
                           (bounds.z_max + bounds.z_min) / 2])
        self._start_sketch(np.array(picked_mesh.cell_normals[0]), center)

    def _visible_sketch_projection_sources(self):
        return tuple(source for actor, source in self.sketch_curve_sources.items()
                     if actor.GetVisibility() and actor.GetPickable())

    def _start_sketch(self, normal, center, *, x_dir=None):
        self._constraint_changes.clear()
        self._constraint_redos.clear()
        self._auto_projected_source = None
        self.selecting_sketch_plane = False
        self.plotter.disable_picking()
        self._end_sketch_plane_visibility()
        auto_project = self.auto_project_coplanar_geometry and not self.sketch_plane_support
        # Starting a sketch removes the old display actors. Capture only
        # positively visible saved geometry before that display transition.
        displayed_curves = self._visible_sketch_projection_sources() if auto_project else ()
        self._clear_sketch_spatial_actors()
        for profile in self.profiles:
            self.plotter.remove_actor(profile['name'], render=False)
        self.profiles.clear()
        self.selected_profile_index = None
        self.selected_profile_indices.clear()
        self._clear_highlight()
        self.active_center = np.asarray(center, dtype=float)
        if self.auto_look_at_sketch:
            self.align_camera_to_normal(normal, render=False)
        central_point = self.active_center

        self.activated_sketch_id = len(self.sketchs_data.keys()) + 1
        self.sketchs_data[self.activated_sketch_id] = {
            "normal": tuple(normal),
            "sketch_func" : [],
            "sketch_profiles": [],
            "sketch_points": [], # only points rendering
            "sketch_render_obj": {
                "points" : [],
                "lines" : []
            } # only rendering
        }
        
        self.sketch_editing = True
        self.pending_sketch = True
        self.sketch_intersection_points = []
        self.active_normal = np.asarray(normal, dtype=float)
        self.active_center = np.array(central_point)
        # Создаем базис плоскости (U и V оси)
        normal = np.asarray(normal, dtype=float)
        # Ищем любой вектор, не параллельный нормали
        ref = np.array([0, 1, 0]) if abs(normal[1]) < 0.9 else np.array([1, 0, 0])
        self.u_axis = np.cross(normal, ref) if x_dir is None else np.asarray(x_dir, dtype=float)
        self.u_axis /= np.linalg.norm(self.u_axis)
        self.v_axis = np.cross(normal, self.u_axis)
        self.active_normal = normal
        self.active_center = np.array(central_point)
        self.update_grid_lod(render=False)
        self.refresh_camera_clipping()
        self.plotter.render()
        self.status_callback("Sketch active. Choose a drawing tool.")
        if auto_project:
            self._auto_project_displayed_coplanar_geometry(displayed_curves)

    def _auto_project_displayed_coplanar_geometry(self, displayed_curves):
        graph = self.parametric_graph
        if graph is None:
            return
        faces = ()
        body = self.plotter.actors.get('main_part')
        if (body is not None and body.GetVisibility() and self.current_part is not None
                and graph.latest_solid is self.current_part):
            mesh = getattr(getattr(body, 'mapper', None), 'dataset', None)
            if isinstance(mesh, pv.PolyData) and 'face_id' in mesh.cell_data:
                faces = tuple(int(index) for index in np.unique(mesh.cell_data['face_id']))
                if self.active_component_occurrence is not None:
                    faces = tuple(index for index in faces
                                  if self.project_selection.component_at_face(index) == self.active_component_occurrence)
        if not faces and not displayed_curves:
            return
        from UI.model.sketch_automatic_projection import project_coplanar_face_edges, project_coplanar_sketch_edges

        draft, identifier = self.new_sketch_candidate(allow_empty=True)
        base = project_coplanar_face_edges(draft, identifier, graph.latest_solid_id, faces) if faces else False
        projected = (project_coplanar_sketch_edges(base or draft, identifier, displayed_curves)
                     if displayed_curves else False)
        if projected or base:
            self.promote_current_sketch(allow_empty=True, draft=(projected or base, identifier))
            message = ('Visible coplanar geometry projected into the new sketch.' if projected
                       else 'Visible coplanar face edges projected into the new sketch.')
            self.status_callback(message)

    def update_grid_lod(self, *args, render=True):
        """Adjust guide density without changing the model-space snap step."""
        if self.sketch_editing:
            self.redraw_grid(render=render)

    def set_grid_step(self, value):
        if not np.isfinite(value) or value <= 0:
            raise ValueError("Grid spacing must be positive and finite.")
        self.grid_step = float(value)
        self.update_grid_lod()

    def set_grid_visible(self, visible):
        self.grid_visible = bool(visible)
        if self.sketch_editing:
            self.redraw_grid()

    def redraw_grid(self, *, render=True):
        actor = self.plotter.actors.get('sketch_grid')

        def clear():
            self._sketch_grid_stamp = self._sketch_grid_actor = None
            if actor is not None:
                self.plotter.remove_actor('sketch_grid', render=render)

        if not self.grid_visible:
            clear()
            return
        origin, u_axis, v_axis = self.active_center, self.u_axis, self.v_axis
        camera = self.plotter.camera
        scale = camera.parallel_scale
        spatial = getattr(self, 'inline_spatial_session', None)
        using_spatial = spatial is not None and spatial.active
        if using_spatial:
            try:
                origin, u_axis, v_axis = spatial.working_grid_frame()
            except ValueError:
                clear()
                return
            if not camera.GetParallelProjection():
                scale = camera.GetDistance() * np.tan(np.radians(camera.GetViewAngle()) / 2.)
        # Follow the visible range, not the camera position, when choosing
        # lattice phase. Rendering and snapping use the same local spacing.
        step = self.grid_step
        if not np.isfinite(step) or step <= 0. or not np.isfinite(scale) or scale <= 0.:
            clear()
            return
        # A square grid of twice the vertical half-span ends inside wide
        # windows. Cover the viewport diagonal, including an in-plane roll.
        renderer = getattr(self.plotter, 'renderer', None)
        width, height = renderer.GetSize() if isinstance(renderer, vtk.vtkRenderer) else (0, 0)
        span = 2. * scale
        if width > 0 and height > 0:
            span = max(span, scale * np.hypot(width / height, 1.) + step)
        if not np.isfinite(span):
            clear()
            return
        # Thin out only the drawn guides. Every remaining line is still
        # on the document lattice, including after panning and zooming.
        minimum = max(span / 250., 8. * scale / height if height > 0 else 0.)
        while step < minimum:
            step *= 5.
        radius = int(np.ceil(min(250., max(10., span / step))))
        dense = height > 0 and step * height < 18. * scale
        offset = np.asarray(camera.focal_point) - origin
        with np.errstate(over='ignore', invalid='ignore'):
            center = np.array((np.dot(offset, u_axis), np.dot(offset, v_axis))) / step
        if not np.isfinite(center).all():
            clear()
            return
        u_center, v_center = (round(value) for value in center)
        light = self._light_sketch_canvas()
        stamp = (radius, u_center, v_center, step, tuple(origin), tuple(u_axis), tuple(v_axis),
                 light, using_spatial, dense)
        owned_actor = actor is not None and actor is self._sketch_grid_actor
        if owned_actor and stamp == self._sketch_grid_stamp:
            return

        offsets = np.arange(-radius, radius + 1, dtype=float)
        u_values, v_values = (u_center + offsets) * step, (v_center + offsets) * step
        lines = np.empty((len(offsets), 4, 2), dtype=float)
        lines[:, 0:2, 0] = u_values[:, None]
        lines[:, 0:2, 1] = v_values[[0, -1]]
        lines[:, 2:4, 0] = u_values[[0, -1]]
        lines[:, 2:4, 1] = v_values[:, None]
        uv = lines.reshape(-1, 2)
        points = origin + uv[:, :1] * u_axis + uv[:, 1:] * v_axis
        cells = np.empty((len(points) // 2, 3), dtype=np.int64)
        cells[:, 0] = 2
        cells[:, 1:] = np.arange(len(points), dtype=np.int64).reshape(-1, 2)
        grid = pv.PolyData(points, lines=cells.ravel())
        # One cached actor for guides and axes. The world plane and snap
        # spacing do not change; only their contrast in the sketch changes.
        ink = np.empty((len(cells), 4), dtype=np.uint8)
        ink[:] = (96, 100, 104, 15 if dense else 27) if light else (154, 172, 190, 17 if dense else 30)
        major_alpha = 42 if light else 46
        ink[0::2, 3][(u_center + offsets) % 5 == 0] = major_alpha
        ink[1::2, 3][(v_center + offsets) % 5 == 0] = major_alpha
        ink[0::2][np.isclose(u_values, 0.)] = (87, 147, 80, 148)
        ink[1::2][np.isclose(v_values, 0.)] = (194, 89, 84, 156)
        grid.cell_data['sketch_grid_rgba'] = ink
        if owned_actor:
            actor.mapper.dataset = grid
        else:
            actor = self.plotter.add_mesh(grid, scalars='sketch_grid_rgba', rgb=True, name='sketch_grid',
                                          pickable=False, reset_camera=False, render=False)
        actor.SetUseBounds(not using_spatial)
        self._sketch_grid_actor, self._sketch_grid_stamp = actor, stamp
        if render:
            self.plotter.render()

    def _active_sketch_bounds(self):
        """Ignore the world axes, zoom-dependent grid and screen annotations."""
        box = vtk.vtkBoundingBox()
        for actor in self.history_edit_actors:
            if isinstance(actor, vtk.vtkActor) and actor.GetVisibility() and actor.GetUseBounds():
                bounds = actor.GetBounds()
                if bounds is not None and vtk.vtkMath.AreBoundsInitialized(bounds):
                    box.AddBounds(bounds)
        if box.IsValid() and box.GetDiagonalLength() > 1e-9:
            bounds = [0.] * 6
            box.GetBounds(bounds)
            return bounds
        # A face sketch can use the solid for scale. On an empty datum
        # plane, focus on its origin instead of the unrelated world triad.
        for key in ('main_part', 'history_sketch_reference'):
            body = self.plotter.actors.get(key)
            if body is not None and body.GetVisibility():
                return body.GetBounds()
        center = list(self.active_center)
        if box.IsValid():
            box.GetCenter(center)
        return [coordinate + sign * self.grid_step * 20.
                for coordinate in center for sign in (-1, 1)]

    def align_camera_to_normal(self, normal, *, render=True):
        """Look squarely at the sketch and frame the editable geometry."""
        n = np.asarray(normal, dtype=float)
        camera = self.plotter.camera
        with self.defer_camera_clipping():
            camera.position = self.active_center + n * 100.
            camera.focal_point = self.active_center
            camera.up = (0, 1, 0) if np.allclose(np.abs(n), [0, 0, 1]) else (0, 0, 1)
            self.plotter.enable_parallel_projection()
            self.plotter.reset_camera(bounds=self._active_sketch_bounds(), render=False)
        if render:
            self.plotter.render()
        
    def _history_snap_points(self):
        sketch = self.history_edit_graph.results[self.history_edit_id]
        plane = tuple(map(tuple, (self.active_center, self.active_normal, self.u_axis, self.v_axis)))
        cached = self._history_snap_cache
        if cached is not None and cached[0] is sketch and cached[1] == plane:
            return cached[2]
        state = sketch.constraint_status
        points = [self.get_global_pos_in_sketch(p) for p in state.points.values()] if state is not None else []
        points.extend(tuple(point) for _, point in (*sketch.mirror_points, *sketch.pattern_points))
        for point in (*sketch.linked_points, *sketch.detached_points):
            world = np.asarray(tuple(point))
            if abs(np.dot(world - self.active_center, self.active_normal)) <= 1e-6:
                points.append(world)
        for name, edge in (*sketch.linked_edges, *sketch.detached_edges, *sketch.offset_edges,
                           *sketch.corner_edges, *sketch.mirror_edges, *sketch.pattern_edges):
            if (name not in sketch.off_plane_edge_names and name not in sketch.reference_section_curves
                    and not edge.is_closed):
                points.extend(tuple(edge.position_at(t)) for t in (0, 1))
        coordinates = np.asarray(points, dtype=float)
        self._history_snap_cache = sketch, plane, coordinates
        return coordinates

    def get_line_placement(self, position, frame, overrides):
        raw = self.get_global_pos_in_sketch(self.get_local_pos_in_sketch(position))
        if self.control_modifier_active():
            from UI.model.sketch_line_snap import LinePlacement
            return LinePlacement(raw if frame is None else frame.resolved(raw, overrides))
        base, _ = self.get_snapped_pos(raw)
        sketch = self.get_current_sketch_data()
        draft_targets, draft_refs = collect_line_snaps(draft_line_segments(sketch['sketch_func'])) if sketch else ((), ())
        history = self.history_edit_graph.results[self.history_edit_id] if self.history_edit_id else None
        history_targets, history_refs = history.line_snaps if history is not None else ((), ())
        targets = draft_targets + history_targets if self.snap_to_points else ()
        curves = ()
        if frame is not None and self.snap_to_points and (self.parametric_graph is not None or self.current_part is None):
            draft_curves = tuple(draft_tangent_curves(sketch['sketch_func'])) if sketch else ()
            curves = draft_curves + (history.line_tangent_curves if history is not None else ())
        prefer_midpoint = self.shift_modifier_active() and (self.parametric_graph is not None or self.current_part is None)
        return resolve_line_placement(raw, base, targets, draft_refs + history_refs,
                                      self.plotter.camera.parallel_scale * .025, frame, overrides,
                                      curves=curves, prefer_midpoint=prefer_midpoint)

    def get_arc_start_supports(self, position):
        if not self.snap_to_points or (self.parametric_graph is None and self.current_part is not None):
            return ()
        sketch = self.get_current_sketch_data()
        tools = sketch['sketch_func'] if sketch else ()
        _, lines = collect_line_snaps(draft_line_segments(tools))
        draft = tuple(arc_start_supports(lines, draft_tangent_curves(tools), self.active_normal))
        history = self.history_edit_graph.results[self.history_edit_id] if self.history_edit_id else None
        supports = draft + (history.arc_start_supports if history is not None else ())
        raw = self.get_global_pos_in_sketch(self.get_local_pos_in_sketch(position))
        return nearest_arc_start(raw, supports, self.plotter.camera.parallel_scale * .025)

    def get_snapped_pos(self, raw_pos) -> tuple[np.ndarray, np.ndarray]:
        """Возвращает точку с привязкой к сетке или точкам скетча"""
        p = np.array(raw_pos)
        
        # 1. ПРОЕКЦИЯ МЫШИ НА ПЛОСКОСТЬ (Чтобы не было погрешностей глубины)
        v = p - self.active_center
        dist_to_plane = np.dot(v, self.active_normal)
        p_on_plane = p - dist_to_plane * self.active_normal
        
        # Existing points take priority; choose the nearest, not the first one.
        if self.snap_to_points:
            points = np.asarray(self.get_active_sketch_points() + self.sketch_intersection_points, dtype=float)
            if self.history_edit_graph is not None and self.history_edit_id is not None:
                history = self._history_snap_points()
                if history.size:
                    points = np.vstack((points, history)) if points.size else history
            else:
                self._history_snap_cache = None
            if points.size:
                delta = points - p_on_plane
                distances = np.einsum('ij,ij->i', delta, delta)
                nearest = distances.argmin()
                point_radius = self.plotter.camera.parallel_scale * 0.025
                if distances[nearest] < point_radius**2:
                    point = points[nearest].copy()
                    return point, self.get_local_pos_in_sketch(point)

        if not self.snap_to_grid:
            return p_on_plane, self.get_local_pos_in_sketch(p_on_plane)
        snap_radius = min(self.grid_step * 0.4, self.plotter.camera.parallel_scale * 0.025)

        # 3. ПРИВЯЗКА К СЕТКЕ (Grid Intersection Snap) - Приоритет №2
        # Переводим 3D координаты в локальные 2D (U, V)
        rel_p = p_on_plane - self.active_center
        u_coord = np.dot(rel_p, self.u_axis)
        v_coord = np.dot(rel_p, self.v_axis)
        
        # Округляем до ближайшего шага сетки
        u_snapped = round(u_coord / self.grid_step) * self.grid_step
        v_snapped = round(v_coord / self.grid_step) * self.grid_step
        
        # Переводим обратно в 3D
        grid_snapped_3d = self.active_center + (u_snapped * self.u_axis) + (v_snapped * self.v_axis)
        
        # Проверяем, достаточно ли мы близко к узлу сетки, чтобы "магнитить"
        if np.linalg.norm(p_on_plane - grid_snapped_3d) < snap_radius:
            return grid_snapped_3d, self.get_local_pos_in_sketch(grid_snapped_3d)

        # Если никуда не примагнитились — возвращаем просто точку на плоскости
        return p_on_plane, self.get_local_pos_in_sketch(p_on_plane)
        
    def redraw_sketch_geometry(self):
        """Render the OCC-split edges without changing the source sketch objects."""
        sketch = self.get_current_sketch_data()
        if not sketch:
            return
        tools = sketch["sketch_func"]
        points_for_constraints = line_points(self)
        add_automatic_coincidences(sketch, points_for_constraints)
        regular = [tool for tool in tools if not getattr(tool, "is_construction", False)]
        construction = [tool for tool in tools if getattr(tool, "is_construction", False)]
        regular_edges = sketch_edges(regular, self.active_normal)
        construction_edges = sketch_edges(construction, self.active_normal)
        parts = split_edges(regular_edges)
        construction_parts = split_edges(construction_edges)
        # A combined split only adds intersections between regular and construction curves.
        all_parts = (split_edges(regular_edges + construction_edges) if regular_edges and construction_edges
                     else parts + construction_parts)
        for actor in self.sketch_edge_actors:
            self.plotter.remove_actor(actor, render=False)
        self.sketch_edge_actors = []
        self.sketch_intersection_points = []
        for edge in all_parts:
            self.sketch_intersection_points.extend((np.array(tuple(edge.position_at(0))),
                                                    np.array(tuple(edge.position_at(1)))))
        for tool in tools:
            for actor in getattr(tool, 'render_obj', {}).get('points', []):
                if hasattr(actor, 'SetVisibility'):
                    actor.SetVisibility(self.sketch_display['points'])
        for edge, is_construction in [(e, False) for e in parts] + [(e, True) for e in construction_parts]:
            count = max(2, min(257, int(edge.length * 8) + 2))
            points = np.asarray([tuple(edge.position_at(t)) for t in np.linspace(0, 1, count)])
            if is_construction:
                # Separate line cells leave visible gaps in construction geometry.
                mesh = pv.PolyData()
                mesh.points = points
                cells = []
                for index in range(0, len(points) - 1, 2):
                    cells.extend((2, index, index + 1))
                mesh.lines = np.asarray(cells, dtype=np.int64)
            else:
                mesh = pv.lines_from_points(points)
            actor = self.plotter.add_mesh(mesh, color="#43889d" if is_construction else "blue", line_width=2,
                                          pickable=False, reset_camera=False, render=False)
            if is_construction and not self.sketch_display['construction']:
                actor.SetVisibility(False)
            self._offset_sketch_stroke(actor)
            self.sketch_edge_actors.append(actor)
        if self.constraint_glyph_actor is not None:
            self.plotter.remove_actor(self.constraint_glyph_actor, render=False)
            self.constraint_glyph_actor = None
        glyph_positions, glyph_labels = [], []
        symbols = {'coincident': 'Coincident', 'midpoint': 'Midpoint', 'horizontal': 'Horizontal', 'vertical': 'Vertical',
                   PROJECTED_ORIGIN_COINCIDENT: 'Linked component origin',
                   'parallel': 'Parallel', 'perpendicular': 'Perpendicular',
                   'tangent_line_circle': 'Tangent', 'tangent_line_arc': 'Tangent',
                   'fixed': 'Fixed', 'distance': 'D', 'horizontal_distance': 'DX', 'vertical_distance': 'DY'}
        from UI.model.sketch_dimensions import DIMENSION_NAMES
        for constraint in (*sketch.get('constraints', []), *line_placement_constraints(sketch),
                           *line_placement_constraints(sketch, history=True)):
            if not self.sketch_display['dimensions' if constraint.kind in DIMENSION_NAMES else 'constraints']:
                continue
            first = (constraint.entities[2] if constraint.kind in TANGENCY_SNAPS and len(constraint.entities) == 3
                     else constraint.entities[0])
            first = first[0] if isinstance(first, tuple) else first
            if first in points_for_constraints:
                glyph_positions.append(self.get_global_pos_in_sketch(points_for_constraints[first][2]))
                label = symbols.get(constraint.kind, constraint.kind)
                if constraint.kind in ('distance', 'horizontal_distance', 'vertical_distance'):
                    label += f' {constraint.value:g}'
                glyph_labels.append(label)
        if glyph_positions and hasattr(self.plotter, 'add_point_labels'):
            self.constraint_glyph_actor = self.plotter.add_point_labels(
                np.asarray(glyph_positions), glyph_labels, name='constraint_glyphs',
                font_size=11, show_points=False, shape=None, always_visible=True, pickable=False)
        self.plotter.render()

    def create_profile_mesh(self):
        for profile in self.profiles:
            self.plotter.remove_actor(profile["name"])
        self.profiles = []
        self.selected_profile_index = None
        self.selected_profile_indices.clear()
        sketch = self.get_current_sketch_data()
        if not sketch:
            return []
        faces = build_profiles(sketch["sketch_func"], self.active_normal)
        for index, face in enumerate(faces):
            name = f"sketch_profile_{self.activated_sketch_id}_{index}"
            mesh = b123d_to_pro_mesh(face)
            actor = self.plotter.add_mesh(mesh, color="#3498db", opacity=0.45,
                                          name=name, pickable=True, reset_camera=False, render=False)
            self.object_visibility.set(actor, "sketch", True)
            # Avoid z-fighting when the sketch lies on a solid face.
            actor.SetPosition(*(np.asarray(self.active_normal) * 1e-4))
            self.profiles.append({"name": name, "face": face, "legacy_sketch_id": self.activated_sketch_id})
        return self.profiles

    def prepare_selected_face_profile(self):
        if self.current_part is None or self.selected_face_id < 0:
            return False
        indices = [self.selected_face_id, *sorted(self.selected_face_ids - {self.selected_face_id})]
        return self.set_extrusion_face_profiles(indices)

    def set_extrusion_face_profiles(self, faces_to_use, anchors=None):
        if self.current_part is None:
            return False
        indices = tuple(dict.fromkeys(faces_to_use))
        if not indices:
            self.clear_temporary_face_profile()
            return True
        faces = list(self.current_part.faces())
        if any(not 0 <= index < len(faces) or faces[index].geom_type != cad_core.GeomType.PLANE for index in indices):
            raise ValueError('Select planar faces for extrusion.')
        first = faces[indices[0]]
        normal, origin = first.normal_at(), first.center()
        if any(abs(normal.dot(faces[index].normal_at())) < 1 - 1e-8
               or abs(normal.dot(faces[index].center() - origin)) > 1e-6 for index in indices[1:]):
            raise ValueError('Select profiles in the same plane.')
        previous = {record['face_index']: record for record in self.profiles if record.get('temporary')}
        stock_profile_indices = {record['face_index']: i for i, record in enumerate(self.profiles)
                                 if record.get('temporary')}
        if not stock_profile_indices or any(index not in stock_profile_indices for index in indices):
            # Sketch actors are still in the scene. Keep their profile records
            # addressable when this command temporarily selects a solid face.
            saved = [record for record in self.profiles if not record.get('temporary')]
            temporary = [previous.get(index, {'name': f'temporary_selected_face_{index}', 'face': faces[index],
                                               'temporary': True, 'face_index': index}) for index in indices]
            self.profiles = [*saved, *temporary]
            stock_profile_indices = {index: i + len(saved) for i, index in enumerate(indices)}
        if anchors:
            for index in indices:
                if index in anchors:
                    self.profiles[stock_profile_indices[index]]['pick_point'] = anchors[index]
        self.active_normal = np.asarray(tuple(normal), dtype=float)
        self.selected_profile_indices = [stock_profile_indices[index] for index in indices]
        self._refresh_profile_selection()
        return True

    def clear_temporary_face_profile(self):
        keep = [(i, record) for i, record in enumerate(self.profiles) if not record.get('temporary')]
        if len(keep) == len(self.profiles):
            return
        remap = {old: new for new, (old, _) in enumerate(keep)}
        self.profiles = [record for _, record in keep]
        self.selected_profile_indices = [remap[i] for i in self.selected_profile_indices if i in remap]
        self._refresh_profile_selection()

    def sole_visible_extrusion_profile(self):
        """Return one visible, pickable sketch profile, never a hidden or temporary face."""
        only = None
        for index, profile in enumerate(self.profiles):
            actor = self.plotter.actors.get(profile['name'])
            if profile.get('temporary') or actor is None or not actor.GetVisibility() or not actor.GetPickable():
                continue
            if only is not None:
                return None
            only = index
        return only

    def extrusion_profile_indices(self):
        if self.selected_profile_index is None:
            return ()
        if self.selected_profile_index not in self.selected_profile_indices:
            return (self.selected_profile_index,)
        return tuple(self.selected_profile_indices)

    def profile_operation_base(self):
        return self.parametric_graph.latest_solid_id if self.parametric_graph is not None else None

    def operation_geometry_selection(self, kind, index, *, anchor=None):
        graph = self.parametric_graph
        if graph is None:
            return {'kind': kind, 'index': int(index)}
        source_id = self.profile_operation_base()
        reference = make_reference(source_id, self.current_part, kind if kind in ('edge', 'vertex') else 'face',
                                   int(index), graph.body_names.get(source_id), anchor=anchor)
        return {'kind': kind, 'reference': reference}

    def pick_extrusion_target(self, kind):
        index, _ = self._get_face_under_mouse()
        if index < 0:
            raise ValueError('Click a face of the target object.')
        return self.operation_geometry_selection(kind, index, anchor=self.cell_picker.GetPickPosition()), int(index)

    def revolution_surfaces(self):
        from UI.model.revolve_surface_limit import REVOLVE_SHELL_LIMIT,exact_revolve_shell
        from UI.model.surface_body import SurfaceBody,SewnSurfaceBody

        graph=self.parametric_graph
        if graph is None:
            return []
        rows=[]
        for index,step in enumerate(graph.features,1):
            value=graph.results.get(step.id)
            if step.suppressed:
                continue
            if isinstance(value,SurfaceBody):
                kind='surface'
            elif isinstance(value,SewnSurfaceBody):
                try:
                    exact_revolve_shell(value)
                except ValueError:
                    continue
                kind=REVOLVE_SHELL_LIMIT
            else:
                continue
            rows.append((f'{index}. {step.name}',{'kind':kind,'feature_id':step.id}))
        return rows

    def pick_revolution_surface(self, options):
        """Pick only eligible, still-visible surface actors at this timeline state."""
        from UI.main.shell_region_picker import SurfaceActorPicker
        from UI.model.revolve_surface_limit import same_visible_revolve_frontier

        scene = self.project_selection.surface_scene
        graph = self.parametric_graph
        if scene is None or graph is None:
            return None
        sources = {}
        for index, option in options.items():
            if isinstance(option, dict):
                witness = scene.selection_source(graph, option.get('feature_id'))
                if witness is not None:
                    sources[index] = witness
        if not sources:
            return None
        history = getattr(self, 'operation_history_preview', None)
        stock = history.actor if history is not None else self.plotter.actors.get('main_part')
        by_actor = {source.actor: index for index, source in sources.items()}
        def coincident(actor, foreground, behind):
            return same_visible_revolve_frontier(self.current_part, sources[by_actor[actor]].native,
                                                 foreground, behind)

        hit = SurfaceActorPicker(self).at_pointer(tuple(by_actor), stock, same_frontier=coincident)
        if hit is not None and (match := by_actor.get(hit[0])) is not None:
            source = sources[match]
            if (self.parametric_graph is graph and self.project_selection.surface_scene is scene
                    and source.corresponds(scene.selection_source(graph, source.identity))):
                return match
        return None

    def pick_revolution_vertex(self):
        face, _ = self._get_face_under_mouse()
        point = self._vertex_on_face(face) if face >= 0 else None
        if point is None:
            raise ValueError('Click a model vertex in the scene.')
        matches = [index for index, vertex in enumerate(self.current_part.vertices())
                   if np.linalg.norm(np.asarray(tuple(vertex.center())) - point) <= 1e-7]
        if len(matches) != 1:
            raise ValueError('The selected vertex is shared or ambiguous.')
        return self.operation_geometry_selection('vertex', matches[0]), matches[0]

    def selected_extrusion_target(self):
        if (self.current_part is None or len(self.selected_face_ids) != 1
                or any(profile.get('temporary') for profile in self.profiles)):
            return None
        index, = self.selected_face_ids
        try:
            return self.operation_geometry_selection('face', index), index
        except ValueError as exc:
            self.status_callback(str(exc))
            return None

    def extrusion_planes(self):
        graph = self.parametric_graph
        features = graph.features if graph is not None else ()
        planes = [(f'{index}. {feature.name}', {'kind': 'plane', 'feature_id': feature.id})
                  for index, feature in enumerate(features, start=1)
                  if isinstance(graph.results.get(feature.id), cad_core.Plane)] if graph is not None else []
        normals = {'XY': (0, 0, 1), 'XZ': (0, 1, 0), 'YZ': (1, 0, 0)}
        for index, plane in enumerate(self.construction_planes, start=1):
            if ('construction', plane['name']) in self.removed_project_objects:
                continue
            normal = np.asarray(plane['normal'] if plane['base'] == 'face' else normals[plane['base']])
            origin = np.asarray(plane.get('origin', (0, 0, 0))) + normal * plane['offset']
            label = f"Offset plane {index} ({plane['base']}, {plane['offset']:g})"
            planes.append((label, {'kind': 'plane', 'origin': origin.tolist(), 'normal': normal.tolist()}))
        return planes

    def sketch_axis_segments(self, index):
        graph = self.parametric_graph
        if graph is not None:
            sketch = graph.results.get(self.profiles[index].get('sketch_id'))
            return getattr(sketch, 'axis_segments', ())
        segments = []
        for tool in (self.get_current_sketch_data() or {}).get('sketch_func', []):
            if tool.type != 'line':
                continue
            for first, second in zip(tool.points, tool.points[1:]):
                start, end = np.asarray(first), np.asarray(second)
                if np.linalg.norm(end - start) > 1e-9:
                    segments.append(({'kind': 'coordinates', 'origin': start.tolist(), 'direction': (end - start).tolist()},
                                     (start, end)))
        return segments

    def pick_revolution_axis(self, index, sketch_line):
        if sketch_line:
            segments = self.sketch_axis_segments(index)
            edges = [cad_core.Edge.make_line(tuple(start), tuple(end)) for _, (start, end) in segments]
            selected = self._nearest_edge(edges, range(len(edges)), samples=2)
            if selected is None:
                raise ValueError('Click a straight line of the sketch.')
            selection = segments[selected][0]
            self.revolution_axis_geometry(index, selection)
            return selection, f'Sketch segment {selected + 1}'
        edge_index = self._edge_at_cursor(straight_only=True)
        if edge_index is not None:
            return self._model_revolution_axis(index, 'edge', edge_index)
        face_index, _ = self._get_face_under_mouse()
        if face_index >= 0:
            return self._model_revolution_axis(index, 'face', face_index)
        raise ValueError('Click a straight edge or a cylindrical face.')

    def _model_revolution_axis(self, profile_index, kind, index):
        selection = self.operation_geometry_selection(kind, index)
        _, direction = self.revolution_axis_geometry(profile_index, selection)
        selection['forward'] = list(direction)
        label = 'Edge' if kind == 'edge' else 'Cylindrical face'
        return selection, f'{label} {index + 1}'

    def selected_revolution_axis(self, profile_index):
        candidates = []
        if self.parametric_graph is not None:
            _, curves = self.selected_sketch_operation_inputs()
            for source_id, name in curves:
                selection = {'kind': 'sketch_curve', 'feature_id': source_id, 'curve': name}
                try:
                    self.revolution_axis_geometry(profile_index, selection)
                except ValueError:
                    continue
                candidates.append((selection, 'Sketch line'))
        if self.current_part is not None:
            for kind, indices in (('edge', self.selected_edge_indices), ('face', self.selected_face_ids)):
                for index in indices:
                    try:
                        candidates.append(self._model_revolution_axis(profile_index, kind, index))
                    except ValueError:
                        continue
        return candidates[0] if len(candidates) == 1 else None

    def extrusion_profile_normal(self, index):
        profile = self.profiles[index]
        if profile.get('temporary') or profile.get('direct_face'):
            return np.array(tuple(profile['face'].normal_at()))
        graph = self.parametric_graph
        sketch = graph.results.get(profile.get('sketch_id')) if graph is not None else None
        return np.array(tuple(sketch.plane.z_dir)) if sketch is not None else self.active_normal

    def build_extrusion(self, index, amount, operation="new_body", offset=0.0,
                        taper=0.0, symmetric=False, second_distance=None, extent="distance", target=None, reverse=False,
                        **options):
        from UI.model.operation_geometry import affected_bodies, thin_sketch_chains
        from UI.model.component_extrude_scope import COMPONENT_EXTRUDE_TARGET,component_target_index,validate_component_extrude_options
        scope=options.pop(COMPONENT_EXTRUDE_TARGET,None)
        active=getattr(self,'active_component_occurrence',None)
        if active is not None and operation!='new_body' and (not isinstance(scope,dict) or scope.get('occurrence')!=active):
            raise ValueError('Choose one reviewed owned body for a component Extrude boolean.')
        if operation == 'new_component':
            if self.parametric_graph is None or self.active_component_occurrence is not None:
                raise ValueError('Activate Root in a parametric design to create an extruded component.')
            operation = 'new_body'
        indices = (index,) if isinstance(index, int) else index
        graph = self.parametric_graph
        curves = options.pop('curves', None)
        tangent_chain = options.pop('thin_tangent_chain', None)
        if tangent_chain is not None and not curves:
            raise ValueError('Tangent Chain needs one or more thin sketch curves.')
        if curves and graph is not None:
            profiles, normal = thin_sketch_chains(curves, curves[0][0], graph.results,
                                                 tangent_chain=tangent_chain, wall=options.get('wall'))
        else:
            if not indices or any(not 0 <= i < len(self.profiles) for i in indices):
                raise ValueError("Select a closed profile or thin sketch chain.")
            records = [self.profiles[i] for i in indices]
            if graph is not None and len({record.get('sketch_id') for record in records}) != 1:
                self._multi_sketch_extrusion_selections(records)
            profiles, normal = [record['face'] for record in records], self.extrusion_profile_normal(indices[0])
        if active is not None and operation == 'new_body' and not curves and len(indices) > 1:
            from UI.model.component_graph import active_component_creation
            from UI.model.component_multi_profile_extrude import owned_extrude_profile_keys
            from UI.model.component_sketch_scope import read_sketch_scope

            owner = active_component_creation(graph, active) if graph is not None else None
            source_id = records[0].get('sketch_id')
            source = graph.feature_step(source_id) if graph is not None and source_id is not None else None
            if (owner is None or source is None or source.kind != 'planar_sketch'
                    or read_sketch_scope(source.parameters) != (owner[0], active)
                    or any(row.get('temporary') or row.get('direct_face') or row.get('sketch_id') != source_id
                           for row in records)):
                raise ValueError('Choose named closed profiles of one component sketch.')
            sketch = graph.results[source_id]
            selectors = [self.profile_selection_parameters(sketch, row['profile_index'], row.get('pick_point'))
                         for row in records]
            owned_extrude_profile_keys({**options, 'operation': operation, 'extent': extent, 'profiles': selectors,
                                        'target': target})
            options['separate_profiles'] = True
        base_id = self.profile_operation_base()
        names, results = (graph.body_names.get(base_id), graph.results) if graph else (None, None)
        if scope is not None:
            validate_component_extrude_options({'operation':operation,'extent':extent,**options,
                                                 'curves':curves,'profile_faces':any(item.get('temporary') for item in records) if not curves else False})
            options['component_scope_index']=component_target_index(graph,scope,names,self.current_part,
                                                                   [item.get('sketch_id') for item in records])
        limit = (extrusion_target(target, self.current_part, base_id, names, results,
                                  extend=options.get('target_extend', 'to_target')) if extent == 'to_object' else None)
        if options.get('start'):
            options['start'] = extrusion_target(options['start'], self.current_part, base_id, names, results)
        if options.get('second_target'):
            options['second_target'] = extrusion_target(
                options['second_target'], self.current_part, base_id, names, results,
                extend=options.get('second_target_extend', 'to_target'))
        if options.get('affected') is not None:
            options['affected'] = affected_bodies(options['affected'], self.current_part, base_id, names)
        for boolean in ('cut', 'intersect'):
            if scope_ids := options.pop(f'{boolean}_scope_body_ids', None):
                from UI.model.extrude_cut_scope import cut_target_indices

                options[f'{boolean}_scope'] = cut_target_indices(scope_ids, names, self.current_part, operation=boolean)
        capture = options.get('capture_cut_scope', False) or options.get('capture_intersect_scope', False)
        result = build_extrusion(profiles, normal, amount, operation, self.current_part, offset, taper, symmetric,
                               second_distance, extent, limit, reverse, **options)
        if capture:
            shape, touched = result
            return shape, tuple(names[index] for index in touched)
        return result

    def commit_parametric_extrusion(self, index, distance, operation='new_body', offset=0.0,
                                    taper=0.0, symmetric=False, second_distance=None, extent='distance', target=None,
                                    reverse=False, **options):
        create_component = operation == 'new_component'
        name = options.pop('component_result_name', None)
        component_context = options.pop('component_context', None)
        active = self.active_component_occurrence
        if component_context is not None or active is not None:
            graph, occurrence = component_context if component_context is not None else (None, None)
            if (graph is None or graph is not self.parametric_graph or not occurrence or occurrence != active
                    or graph.latest_solid is not self.current_part):
                raise ValueError('The modeling context changed. Open Extrude again.')
            if operation != 'new_body':
                from UI.model.component_extrude_scope import COMPONENT_EXTRUDE_TARGET
                scope=options.get(COMPONENT_EXTRUDE_TARGET)
                if not isinstance(scope,dict) or scope.get('occurrence')!=active:
                    raise ValueError('Choose one reviewed owned body for a component Extrude boolean.')
        feature = self.extrusion_feature(index, distance, 'new_body' if create_component else operation, offset,
                                         taper, symmetric, second_distance, extent, target, reverse, **options)
        if component_context is not None:
            from UI.model.extrude_component import extrude_into_active_component

            candidate = extrude_into_active_component(graph, feature, occurrence)
            self.install_parametric_graph(candidate, preserve_camera=True, component_new_body=True)
            self.parametric_sketch_id = None
            return feature.id
        if create_component:
            from UI.model.extrude_component import extrude_new_component

            if self.parametric_graph is None or self.active_component_occurrence is not None:
                raise ValueError('Activate Root in a parametric design to create an extruded component.')
            candidate, _ = extrude_new_component(self.parametric_graph, feature, name)
            self.install_parametric_graph(candidate, preserve_camera=True)
            self.parametric_sketch_id = None
            return feature.id
        return self._install_profile_feature(feature)

    def extrusion_feature(self, index, distance, operation='new_body', offset=0.0,
                          taper=0.0, symmetric=False, second_distance=None, extent='distance', target=None,
                          reverse=False, *, expressions=None, **options):
        args = {'distance':float(distance), 'operation':operation, 'offset':float(offset),
                'taper':float(taper), 'symmetric':bool(symmetric),
                'second_distance':float(second_distance) if second_distance is not None else None, 'extent':extent}
        if extent == 'to_object':
            args['target'] = target
        if extent == 'to_object' or options.get('second_extent') or options.get('directional_all'):
            args['reverse'] = bool(reverse)
        args.update(options)
        args.update(expressions or {})
        if curves := args.get('curves'):
            graph = self.parametric_graph
            if (base_id := self.profile_operation_base()) is not None:
                args['base_id'] = base_id
            return Feature.create('Extrude', 'extrude', args, curves[0][0])
        indices = (index,) if isinstance(index, int) else index
        if self.parametric_graph is not None and indices and all(0 <= i < len(self.profiles) for i in indices):
            records = [self.profiles[i] for i in indices]
            if len({record.get('sketch_id') for record in records}) > 1:
                args['profiles'] = self._multi_sketch_extrusion_selections(records)
                if (base_id := self.profile_operation_base()) is not None:
                    args['base_id'] = base_id
                return Feature.create('Extrude', 'extrude', args, args['profiles'][0]['sketch_id'])
        return self._profile_feature(index, 'Extrude', 'extrude', args)

    def _multi_sketch_extrusion_selections(self, records):
        from UI.model.operation_geometry import MULTI_EXTRUDE_MAX_PROFILES

        if len(records) > MULTI_EXTRUDE_MAX_PROFILES:
            raise ValueError('Select at most 128 profiles for a multi-sketch Extrude.')
        selections, identities = [], set()
        for profile in records:
            identity = profile.get('sketch_id')
            sketch = self.parametric_graph.results.get(identity)
            if sketch is None or not hasattr(sketch, 'profiles') or profile.get('temporary'):
                raise ValueError('Multi-sketch Extrude needs closed sketch profiles, not model faces.')
            index = profile['profile_index']
            if (identity, index) in identities:
                raise ValueError('The same profile was selected more than once.')
            identities.add((identity, index))
            selections.append({'sketch_id': identity, **self.profile_selection_parameters(
                sketch, index, profile.get('pick_point'))})
        return selections

    def commit_parametric_revolution(self, index, axis, angle, operation='new_body', **options):
        context=options.pop('component_context',None)
        active=self.active_component_occurrence
        if active is not None or context is not None:
            graph,occurrence=context if context is not None else (None,None)
            if (graph is None or graph is not self.parametric_graph or occurrence!=active
                    or not occurrence or self.current_part is not graph.latest_solid):
                raise ValueError('The modeling context changed. Open Revolve again.')
            from UI.model.component_revolve_scope import revolve_into_active_component
            feature=self.revolution_feature(index,axis,angle,operation,**options)
            candidate=revolve_into_active_component(graph,feature,occurrence)
            self.install_parametric_graph(candidate,preserve_camera=True,component_new_body=True)
            self.parametric_sketch_id=None
            return feature.id
        return self._install_profile_feature(self.revolution_feature(index, axis, angle, operation, **options))

    def revolution_feature(self, index, axis, angle, operation='new_body', *, expressions=None, **options):
        args = {'angle':float(angle), 'operation':operation, **options}
        args.update(expressions or {})
        args['sketch_axis' if isinstance(axis, str) else 'axis_selection'] = axis
        return self._profile_feature(index, 'Revolve', 'revolve', args)

    def _profile_feature(self, index, name, kind, args):
        indices = (index,) if isinstance(index, int) else index
        if self.parametric_graph is None or not indices or any(not 0 <= i < len(self.profiles) for i in indices):
            raise ValueError('Select a parametric sketch profile.')
        profiles = [self.profiles[i] for i in indices]
        base_id = self.profile_operation_base()
        if all(profile.get('temporary') for profile in profiles):
            input_id = base_id
            args['profile_faces'] = [
                self.operation_geometry_selection('face', profile['face_index'],
                                                  anchor=profile.get('pick_point'))['reference'] for profile in profiles
            ]
        else:
            input_id = profiles[0].get('sketch_id')
            sketch = self.parametric_graph.results.get(input_id)
            if sketch is None:
                raise ValueError('The selected profile is not part of a parametric sketch.')
            if any(profile.get('sketch_id') != input_id for profile in profiles):
                raise ValueError('Select profiles from the same sketch.')
            if not isinstance(sketch, cad_core.Face):
                if kind == 'extrude':
                    args['along_sketch_normal'] = True
                selections = [self.profile_selection_parameters(sketch, profile['profile_index'], profile.get('pick_point'))
                              for profile in profiles]
                if len(selections) == 1:
                    args.update(selections[0])
                else:
                    args['profiles'] = selections
        if base_id: args['base_id'] = base_id
        return Feature.create(name, kind, args, input_id)

    def _install_profile_feature(self, feature):
        graph = FeatureGraph([*self.parametric_graph.features, feature], self.parametric_graph.parameters,
                             previous=self.parametric_graph)
        self.install_parametric_graph(graph)
        self.parametric_sketch_id = None
        return feature.id

    @staticmethod
    def profile_selection_parameters(sketch, index, anchor=None):
        from UI.model.feature_graph import sketch_profile_witness
        key = sketch.profile_keys[index]
        if key is not None:
            selection = {'profile_index': index, 'profile_count': len(sketch.profiles), 'profile_key': key}
            witness = sketch_profile_witness(sketch, index, anchor)
            if witness is not None:
                selection['profile_witness'] = witness
            return selection
        if len(sketch.profiles) > 1:
            raise ValueError('The selected profile cannot be identified unambiguously after rebuild.')
        return {'profile_index': index, 'profile_count': len(sketch.profiles)}

    def extrude_profile(self, index, amount, operation="new_body", offset=0.0,
                        taper=0.0, symmetric=False, second_distance=None, extent="distance"):
        result = self.build_extrusion(index, amount, operation, offset, taper, symmetric, second_distance, extent)
        self.commit_result(result)
        return result

    def build_revolution(self, index, axis, angle, operation="new_body", **options):
        from UI.model.operation_geometry import affected_bodies
        indices = (index,) if isinstance(index, int) else index
        if not indices or any(not 0 <= i < len(self.profiles) for i in indices):
            raise ValueError("Select at least one closed profile.")
        if self.parametric_graph is not None and len({self.profiles[i].get('sketch_id') for i in indices}) != 1:
            raise ValueError('Select profiles from the same sketch.')
        origin, direction = self.revolution_axis_geometry(indices[0], axis)
        graph = self.parametric_graph
        source_id = self.profile_operation_base()
        names, results = (graph.body_names.get(source_id), graph.results) if graph else (None, None)
        from UI.model.component_revolve_scope import COMPONENT_REVOLVE_SCOPE,reviewed_revolve_index
        scope=options.pop(COMPONENT_REVOLVE_SCOPE,None)
        if scope is not None:
            args={'operation':operation,**options,COMPONENT_REVOLVE_SCOPE:scope}
            args['sketch_axis' if isinstance(axis,str) else 'axis_selection']=axis
            profile_ids=[self.profiles[i].get('sketch_id') for i in indices]
            options['component_scope_index']=reviewed_revolve_index(graph,args,self.current_part,names,profile_ids)
        if 'opposite_target' in options:
            from UI.model.revolve_surface_limit import paired_revolve_limit_ids

            paired_revolve_limit_ids(options)
            options['opposite_target'] = revolution_limit(
                options['opposite_target'], self.current_part, source_id, names, results)
        if options.get('target'):
            options['target'] = revolution_limit(options['target'], self.current_part, source_id, names, results)
        if options.get('affected'):
            options['affected'] = affected_bodies(options['affected'], self.current_part, source_id, names)
        return build_revolution([self.profiles[i]['face'] for i in indices],
                                origin, direction, angle, operation, self.current_part, **options)

    def revolution_axis_geometry(self, index, axis):
        graph = self.parametric_graph
        source_id = self.profile_operation_base()
        sketch = graph.results.get(self.profiles[index].get('sketch_id')) if graph else None
        if isinstance(axis, str):
            if self.profiles[index].get('temporary') or self.profiles[index].get('direct_face'):
                plane = cad_core.Plane(self.profiles[index]['face'])
                return tuple(plane.origin), tuple(plane.x_dir if axis == 'horizontal' else plane.y_dir)
            if sketch is not None:
                plane = sketch.plane
                return tuple(plane.origin), tuple(plane.x_dir if axis == 'horizontal' else plane.y_dir)
            return self.active_center, self.u_axis if axis == 'horizontal' else self.v_axis
        return revolution_axis(axis, sketch if hasattr(sketch, 'axis_segments') else None, self.current_part, source_id,
                               graph.body_names.get(source_id) if graph else None, graph.results if graph else None)

    def build_primitive(self, kind, dimensions, position, operation):
        return build_primitive(kind, dimensions, position, operation, self.current_part)

    def convert_legacy_model(self):
        if self.parametric_graph is not None: raise ValueError('This model is already parametric.')
        if self.sketch_editing or self.pending_sketch or self.selecting_sketch_plane:
            raise ValueError('Finish or cancel the current sketch first.')
        from UI.model.legacy_conversion import convert_snapshot
        graph = convert_snapshot(self.current_part, self.undo_stack, self.redo_stack,
                                 {'entries': self.timeline.entries, 'cursor': self.timeline.cursor})
        self.install_parametric_graph(graph, reset_history=True)
        self.legacy_migration_redo = None
        self.status_callback('Model converted; existing solid is a frozen base. Undo restores the snapshot history.')

    def commit_component_primitive(self, graph, occurrence, kind, dimensions, position):
        from UI.model.component_graph import build_component_primitive

        if (graph is None or self.parametric_graph is not graph or graph.latest_solid is not self.current_part
                or self.active_component_occurrence != occurrence):
            raise ValueError('The modeling context changed. Open the primitive command again.')
        candidate = build_component_primitive(graph, occurrence, kind, dimensions, position)
        self.install_parametric_graph(candidate, preserve_camera=self.current_part is not None, component_new_body=True)

    def install_parametric_graph(self, graph, record=True, reset_history=False, allow_empty=False,
                                 *, preserve_camera=False, component_new_body=False, component_sketch=None,
                                 initial_undo=None, modeling_mode_switch=False, component_datum=None,
                                 component_sketch_redefinition=None, component_profile_extrude_edit=None,
                                 insert_at=None, component_pose=False):
        from UI.model.component_graph import COMPONENT_CONTEXT_UNSUPPORTED, active_component_creation
        from UI.model.history_marker import marker_after_change

        active_graph = self.parametric_graph
        marker = getattr(self, 'marker_edit', None)
        if reset_history:
            self.marker_edit = marker = None
        if not reset_history and active_graph is not None and active_graph.design_intent != graph.design_intent:
            raise ValueError('An operation cannot change the active design type.')
        from UI.model.direct_document_mode import direct_document_root,finalize_direct_document_edit
        if record and not reset_history and active_graph is not None:
            old_mode,new_mode=direct_document_root(active_graph),direct_document_root(graph)
            if modeling_mode_switch:
                if (old_mode is None)==(new_mode is None):
                    raise ValueError('Choose a different modeling mode first.')
            elif old_mode is not None:
                graph=finalize_direct_document_edit(active_graph,graph)
            elif new_mode is not None:
                raise ValueError('Change the document modeling mode explicitly.')
        if initial_undo is not None and (self.parametric_graph is not None or not record or reset_history):
            raise ValueError('An initial Undo baseline requires a new recorded parametric history.')
        baseline = initial_undo.to_data() if initial_undo is not None else None
        active = self.active_component_occurrence
        if active is not None and record and not reset_history and not component_new_body:
            from UI.model.component_sketch_scope import (
                check_component_sketch_commit, check_component_sketch_redefinition,
            )
            from UI.model.component_datum_scope import check_component_datum_commit
            allowed_sketch=component_sketch is not None and check_component_sketch_commit(active_graph,graph,component_sketch,active)
            allowed_datum=component_datum is not None and check_component_datum_commit(active_graph,graph,component_datum,active)
            allowed_redefinition = (component_sketch_redefinition is not None and check_component_sketch_redefinition(
                active_graph, graph, component_sketch_redefinition, active))
            allowed_profile_edit = False
            if component_profile_extrude_edit is not None:
                from UI.model.component_multi_profile_extrude import check_owned_extrude_history_edit

                allowed_profile_edit = check_owned_extrude_history_edit(
                    active_graph, graph, component_profile_extrude_edit, active)
            if not (allowed_sketch or allowed_datum or allowed_redefinition or allowed_profile_edit):
                raise ValueError(COMPONENT_CONTEXT_UNSUPPORTED)
        previous_graph = marker.graph if marker is not None else active_graph
        if marker is not None and record:
            from UI.model.history_replay import replay_after_edit
            if active_graph is not marker.prefix:
                raise ValueError('The history marker changed. Start the operation again.')
            graph = replay_after_edit(marker.graph, marker.step, graph)
            allow_empty = True
        # Ordinary edits arrive as a prefix. Timeline insertions, Undo, Redo
        # and Compute All already supply a complete graph. Only display the
        # prefix in either case, and record the complete document for Undo.
        next_marker = marker
        if marker is not None and graph is not marker.prefix:
            insert_at = marker.step if marker.resume_step is None else marker.resume_step
        if insert_at is not None:
            next_marker = marker_after_change(previous_graph, insert_at, graph)
            preserve_camera = True
        document_graph = next_marker.graph if next_marker else graph
        if next_marker is not None:
            graph = next_marker.prefix
        solid = graph.latest_solid
        if solid is None and self.current_part is not None and not allow_empty:
            raise ValueError('The graph has no active solid result.')
        if active is not None and (reset_history or active_component_creation(graph, active) is None):
            self.active_component_occurrence = None
        if not reset_history and marker is None:
            document_graph.inherit_body_materials(active_graph)
            if next_marker is not None:
                graph.inherit_body_materials(document_graph)
        previous = previous_graph.to_data() if previous_graph is not None else None
        if marker is None and next_marker is None and previous is not None and not reset_history and solid is self.current_part:
            data = graph.to_data()
            decorations = ('parameter_annotations', 'body_materials')
            from UI.model.component_graph import same_model_after_component_edit
            from UI.model.surface_body import same_solid_after_surface_edit
            from UI.model.material_body_identity import is_material_identity_alias
            decorated_only = (any(previous.get(key) != data.get(key) for key in decorations)
                              and previous['parameters'] == data['parameters']
                              and previous['features'] == data['features'])
            if (decorated_only or same_model_after_component_edit(previous, data)
                    or same_solid_after_surface_edit(previous, data)
                    or is_material_identity_alias(active_graph,graph,previous,data)):
                # Keep the native actor and topology for metadata-only edits.
                # Browser refresh reapplies inherited material and component tints.
                self.parametric_graph = graph
                if self.project_selection.components:
                    self.clear_scene_hover(render=False)
                    self.project_selection.refresh_component_highlights()
                    self.plotter.render()
                from UI.model.joint_origin import JointOrigin
                for feature_id in tuple(self.visible_datum_planes):
                    if isinstance(graph.results.get(feature_id), JointOrigin):
                        self.set_datum_plane_visible(feature_id, False)
                        self.set_datum_plane_visible(feature_id, True)
                if record:
                    self.graph_undo.append(previous)
                    self.graph_redo.clear()
                self.timeline_callback()
                if previous.get('body_materials') != data.get('body_materials'):
                    self.plotter.render()
                return
        visible_spatial = []
        visible_datums = () if reset_history else tuple(self.visible_datum_planes)
        if not preserve_camera:
            for feature_id in tuple(self.visible_datum_planes):
                self.set_datum_plane_visible(feature_id, False)
        if not reset_history and not self.sketch_editing:
            visible_spatial = [feature_id for feature_id, actors in self.sketch_spatial_by_feature.items()
                               if any(self.object_visibility.intent(actor) for actor in actors)]
        if solid is not None:
            if component_pose and preserve_camera and marker is None and next_marker is None:
                self.display_result(solid, fit_camera=False, component_pose=True)
            elif preserve_camera:
                self.display_result(solid, fit_camera=False)
            else:
                self.display_result(solid)
        else:
            self.project_selection.clear()
            self._clear_sketch_spatial_actors()
            if self.current_part is not None:
                self._restore_result(None)
            else:
                self.plotter.remove_actor('main_part')
            self.pending_sketch = False
            self.profile_selection_callback = None
            self.selecting_multiple_profiles = False
            for profile in self.profiles:
                self.plotter.remove_actor(profile['name'])
            self.profiles = []
            self.selected_profile_index = None
            self.selected_profile_indices.clear()
        if preserve_camera:
            for feature_id in tuple(self.visible_datum_planes):
                self.set_datum_plane_visible(feature_id, False)
        self.parametric_graph = graph
        self.marker_edit = next_marker
        thread_scene = getattr(self, 'thread_scene', None)
        if thread_scene is None and any(feature.kind == 'thread' and feature.parameters.get('modeled') is False
                                        for feature in graph.features):
            from UI.model.thread_scene import ThreadScene

            self.thread_scene = thread_scene = ThreadScene(self.plotter)
        if thread_scene is not None and reset_history:
            thread_scene.set_hidden(())
        show_threads = thread_scene is not None and thread_scene.sync(graph, solid)
        for feature_id in visible_datums:
            self.set_datum_plane_visible(feature_id, True)
        if reset_history or previous is None:
            self.graph_undo.clear()
            self.graph_redo.clear()
            if baseline is not None:
                self.graph_undo.append(baseline)
        elif record and previous != document_graph.to_data():
            self.graph_undo.append(previous)
            self.graph_redo.clear()
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.timeline = Timeline()
        removals_changed = self.sync_project_removals()
        for feature_id in visible_spatial:
            if feature_id in graph.results:
                self._show_sketch_spatial_geometry(feature_id, graph.results[feature_id])
        if visible_spatial or visible_datums or removals_changed or show_threads:
            self.refresh_camera_clipping()
            self.plotter.render()
        self.timeline_callback()

    def commit_result(self, part, title="Solid operation", parameters=None):
        if self.parametric_graph is not None:
            raise ValueError('This operation is not yet supported in parametric mode; use the Timeline editor.')
        # Validate metadata before modifying the model.
        from UI.model.timeline import validate_entry
        record = validate_entry({'title': title, 'parameters': parameters or {}})
        previous = self.current_part
        self.display_result(part)
        self.undo_stack.append(previous)
        self.redo_stack.clear()
        self.legacy_migration_redo = None
        self.timeline.append(record['title'], record['parameters'])
        self.timeline_callback()

    def _clear_cad_pick_caches(self):
        self.clear_timeline_geometry()
        self._face_cache.clear()
        self._screen_edges.clear()
        self._hover_locators.clear()
        self._hover_cell_picker.InitializePickList()
        self._hover_cell_picker.RemoveAllLocators()
        self._seed_boundary_cache.clear()
        self._volume_boundary_bounds.clear()
        self._selection_body_groups = None
        self._canonical_body_mesh = None

    def _restore_result(self, part):
        if (thread_scene := getattr(self, 'thread_scene', None)) is not None:
            thread_scene.clear()
        if part is not None:
            self.display_result(part)
        else:
            self.clear_scene_selection(render=False)
            self._clear_cad_pick_caches()
            self.current_part = None
            self.plotter.remove_actor("main_part")
            self.plotter.render()

    def history_point_coincidences(self, name):
        if self.history_edit_id is None:
            return []
        feature = next(item for item in self.history_edit_graph.features if item.id == self.history_edit_id)
        return [index for index, item in enumerate(feature.parameters.get('constraints', []))
                if item['kind'] in ('coincident', 'coincident_origin') and name in item['entities']]

    def delete_history_point_coincidences(self, names, *, expected_graph, expected_sketch):
        # The menu can remain open after Undo, a document switch or geometry
        # publication changes what a constraint index refers to.
        if self.history_edit_graph is not expected_graph or self.history_edit_id != expected_sketch:
            self.status_callback('The sketch changed. Select the points again.')
            return False
        indices = sorted({index for name in names for index in self.history_point_coincidences(name)})
        return self.delete_history_constraints(indices)

    def convert_history_radial_dimension(self, index, *, expected_graph=None, expected_sketch=None):
        if (not self.sketch_editing or self.history_edit_id is None or self.sketch_modifier is not None
                or self.active_tool is not None or self.interaction_locked):
            return False
        graph, identity = self.history_edit_graph, self.history_edit_id
        if expected_graph is not None and (expected_graph is not graph or expected_sketch != identity):
            self.status_callback('The sketch changed. Select the dimension again.')
            return False
        from UI.model.sketch_dimensions import (convert_radial_dimension, dimension_annotation, radial_display_kind,
                                                radial_switch_preserves_scene)
        feature = graph.feature_step(identity)
        constraints = feature.parameters.get('constraints', [])
        if (not 0 <= index < len(constraints) or self.history_dimension_editor_index is not None
                or self.history_dimension_drag is not None):
            return False
        projection = self.history_dimension_projection
        annotation = None
        try:
            if constraints[index].get('parameter_name'):
                candidate = graph.with_radial_reference_display(identity, index)
            else:
                candidate = convert_radial_dimension(graph, identity, index)
            if (projection is not None and index in projection.dimensions
                    and radial_switch_preserves_scene(graph, candidate, identity, index)):
                entry = candidate.feature_step(identity).parameters['constraints'][index]
                annotation = dimension_annotation(
                    entry, candidate.results[identity].constraint_status, candidate.values_for(identity),
                    self.document_units, precision=self.dimension_precision)
        except (ValueError, RuntimeError) as exc:
            self.status_callback(str(exc))
            return False
        self.record_sketch_constraint_change(candidate)
        self.history_edit_graph = candidate
        if annotation is not None:
            projection.update_annotation(index, annotation, kind=radial_display_kind(entry))
            self.plotter.render()
        else:
            self.render_history_sketch()
        self.status_callback('Radius / Diameter display changed; geometry is unchanged.' if annotation is not None else
                             'Radius / Diameter display changed.')
        return True

    def move_history_angle_to_opposite_sector(self, index, *, expected_graph, expected_sketch, adjacent=False):
        if (not self.sketch_editing or self.history_edit_id is None or self.sketch_modifier is not None
                or self.active_tool is not None or self.interaction_locked
                or self.history_dimension_editor_index is not None or self.history_dimension_drag is not None):
            return False
        graph, identity = self.history_edit_graph, self.history_edit_id
        if expected_graph is not graph or expected_sketch != identity:
            self.status_callback('The sketch changed. Select the dimension again.')
            return False
        projection = self.history_dimension_projection
        if (tuple(self.history_selection_items) != (('constraint', index),)
                or projection is None or index not in projection.dimensions):
            return False
        from UI.model.sketch_dimensions import dimension_annotation
        try:
            change = graph.with_adjacent_angular_label if adjacent else graph.with_opposite_angular_label
            candidate = change(identity, index)
            constraint = candidate.feature_step(identity).parameters['constraints'][index]
            annotation = dimension_annotation(
                constraint, candidate.results[identity].constraint_status, candidate.values_for(identity),
                self.document_units, precision=self.dimension_precision)
        except (ValueError, RuntimeError) as exc:
            self.status_callback(str(exc))
            return False
        self.record_sketch_constraint_change(candidate)
        self.history_edit_graph = candidate
        projection.update_annotation(index, annotation, kind='angle')
        self.plotter.render()
        self.status_callback('Angle label moved; geometry is unchanged.')
        return True

    def toggle_history_dimension_mode(self, index):
        if (not self.sketch_editing or self.history_edit_id is None or self.sketch_modifier is not None
                or self.active_tool is not None or self.interaction_locked):
            return False
        from UI.model.sketch_dimensions import DIMENSION_NAMES, measure_dimension, update_sketch_dimension
        graph, feature_id = self.history_edit_graph, self.history_edit_id
        feature = next(item for item in graph.features if item.id == feature_id)
        constraints = feature.parameters.get('constraints', [])
        if not 0 <= index < len(constraints) or constraints[index]['kind'] not in DIMENSION_NAMES:
            return False
        dimension = constraints[index]
        driven = not dimension.get('driven', False)
        try:
            state = graph.results[feature_id].constraint_status
            value = measure_dimension(dimension, state)
            candidate = update_sketch_dimension(graph, feature_id, dimension, str(value), index, driven=driven)
            if not driven and candidate.results[feature_id].constraint_status.degrees_of_freedom >= state.degrees_of_freedom:
                raise ValueError('This dimension is already defined by other sketch constraints.')
        except (ValueError, RuntimeError) as exc:
            self.status_callback(str(exc))
            return False
        self.record_sketch_constraint_change(candidate)
        self.history_edit_graph = candidate
        self.render_history_sketch()
        self.status_callback('Reference dimension.' if driven else 'Driving dimension.')
        return True

    def remove_sketch_corner(self, key):
        if (not self.sketch_editing or self.history_edit_id is None or self.sketch_modifier is not None
                or self.active_tool is not None or self.interaction_locked):
            return False
        from UI.model.sketch_corners import update_corner_graph
        try:
            candidate = update_corner_graph(self.history_edit_graph, self.history_edit_id, key, remove=True)
        except (ValueError, RuntimeError) as exc:
            self.status_callback(str(exc))
            return False
        self.record_sketch_constraint_change(candidate)
        self.history_edit_graph = candidate
        self.history_selection = None
        self.render_history_sketch()
        self.sketch_activity_callback()
        self.status_callback('Sketch corner removed. Original curves restored.')
        return True

    def unlink_sketch_offset(self, offset_id):
        if (not self.sketch_editing or self.history_edit_id is None or self.sketch_modifier is not None
                or self.active_tool is not None or self.interaction_locked):
            return False
        from UI.model.sketch_offset import detach_sketch_offset
        try:
            candidate = detach_sketch_offset(self.history_edit_graph, self.history_edit_id, offset_id)
        except (ValueError, RuntimeError) as exc:
            self.status_callback(str(exc))
            return False
        self.record_sketch_constraint_change(candidate)
        self.history_edit_graph = candidate
        self.history_selection = None
        self.render_history_sketch()
        self.status_callback('Offset link broken. The exact curves remain in the sketch.')
        return True

    def delete_history_constraints(self, indices=None):
        if (not self.sketch_editing or self.history_edit_id is None or self.sketch_modifier is not None
                or self.active_tool is not None or self.interaction_locked or self.history_drag_name is not None
                or self.history_dimension_drag is not None or self.history_dimension_editor_index is not None):
            return False
        if indices is None:
            indices = [index for kind, index in self.history_selection_items if kind == 'constraint']
            offsets = [identifier for kind, identifier in self.history_selection_items if kind == 'offset']
            if not indices and offsets:
                if len(self.history_selection_items) != 1:
                    self.status_callback('Select one offset on its own before breaking its link.')
                    return False
                return self.unlink_sketch_offset(offsets[0])
            if not self.history_selection_items and self.hover_target is not None and self.hover_target[0] == 'constraint':
                indices = [self.hover_target[1]]
        if not indices:
            return False
        from UI.model.sketch_drag import remove_sketch_constraints
        try:
            candidate = remove_sketch_constraints(self.history_edit_graph, self.history_edit_id, indices,
                                                  keep_solved_geometry=True)
        except (ValueError, RuntimeError) as exc:
            self.status_callback(str(exc))
            return False
        self.record_sketch_constraint_change(candidate)
        self.history_selection = None
        self.history_edit_graph = candidate
        self.render_history_sketch()
        self.status_callback('Selected sketch constraints removed.')
        return True

    def _restore_constraint_change(self, *, redo=False):
        source, target = ((self._constraint_redos, self._constraint_changes) if redo else
                          (self._constraint_changes, self._constraint_redos))
        if (not source or self.history_edit_id is None or self.active_tool is not None
                or self.sketch_modifier is not None or self.interaction_locked
                or self.history_dimension_editor_index is not None or self.history_dimension_drag is not None):
            return False
        before, after = source[-1]
        # A stale snapshot must never overwrite an unrelated edit.
        graph, identity = self.history_edit_graph, self.history_edit_id
        existing, requested = (before, after) if redo else (after, before)
        if graph.to_data() != existing:
            return False
        from UI.model.radial_dimension_history import dimension_history_change
        from UI.model.sketch_dimensions import dimension_annotation, radial_display_kind

        projection = self.history_dimension_projection
        change = dimension_history_change(existing, requested, identity) if projection is not None else None
        if change is not None and change.index not in projection.dimensions:
            change = None
        candidate = None if change is None else change.reuse_solved_graph(graph, identity, requested)
        if candidate is None:
            try:
                candidate = FeatureGraph.from_data(requested, previous=graph)
            except (ValueError, RuntimeError) as error:
                self.status_callback(str(error))
                return False
        annotation = None
        if change is not None and change.preserves_scene(graph, candidate, identity):
            try:
                annotation = dimension_annotation(
                    change.restored, candidate.results[identity].constraint_status, candidate.values_for(identity),
                    self.document_units, precision=self.dimension_precision)
            except ValueError:
                pass  # The ordinary redraw also handles an unavailable annotation.
        self._history_edit_graph = candidate
        self._sketch_baseline = requested
        target.append(source.pop())
        if annotation is not None:
            projection.update_annotation(change.index, annotation, kind=radial_display_kind(change.restored))
            self.set_history_selection((), render=False)
            self.plotter.render()
        else:
            self.history_selection = None
            self.render_history_sketch()
        self.status_callback('Sketch edit redone.' if redo else 'Sketch edit undone.')
        return True

    def undo_solid(self):
        if self.interaction_locked:
            self.status_callback('Finish or cancel the current operation before changing model history.')
            return False
        if self.sketch_editing:
            return self._step_sketch_history()
        if self.selecting_sketch_plane or self.pending_sketch:
            self.status_callback('Finish or cancel the current sketch before undo.')
            return False
        if self.parametric_graph is not None:
            if not self.graph_undo:
                if self.marker_edit is None and len(self.parametric_graph.features) == 1 and self.parametric_graph.features[0].kind == 'frozen_body' and 'legacy_backup' in self.parametric_graph.features[0].parameters:
                    from UI.model.legacy_conversion import restore_snapshot
                    graph_data = self.parametric_graph.to_data()
                    body, undo, redo, timeline = restore_snapshot(self.parametric_graph)
                    self.display_result(body)
                    self.parametric_graph = None
                    self.undo_stack, self.redo_stack = undo, redo
                    self.timeline = Timeline()
                    self.timeline.entries, self.timeline.cursor = timeline['entries'], timeline['cursor']
                    self.legacy_migration_redo = graph_data
                    self.timeline_callback()
                    self.status_callback('Legacy model and its snapshot history restored.')
                    return True
                self.status_callback("Nothing to undo.")
                return False
            self._restore_graph_edit(self.graph_undo, self.graph_redo)
            self.status_callback("Parametric edit undone.")
            return True
        entry = self.timeline.entries[self.timeline.cursor - 1] if self.timeline.cursor else None
        auxiliary = entry is not None and self._removed_snapshot_object(entry) is not None
        if self.profiles and not auxiliary and (entry is None or entry['title'] != 'Delete body'):
            self.status_callback("Finish or cancel the current sketch before undoing a solid operation.")
            return False
        if not self.undo_stack:
            self.status_callback("Nothing to undo.")
            return False
        target = self.undo_stack[-1]
        current = self.current_part
        if not auxiliary:
            self._restore_result(target)
        self.legacy_migration_redo = None
        self.undo_stack.pop()
        self.redo_stack.append(current)
        self.timeline.undo()
        self.sync_project_removals()
        if auxiliary:
            self.plotter.render()
        self.timeline_callback()
        self.status_callback("Solid operation undone.")
        return True

    def _restore_graph_edit(self, source, destination):
        from UI.model.component_graph import ASSEMBLY_JOINT_KINDS
        from UI.model.component_placement import COMPONENT_PLACEMENT_KINDS
        from UI.model.history_marker import document_model

        _, current = document_model(self)
        previous = current.to_data()
        # A pose change keeps the same model in view. Do not frame the whole
        # assembly again when the user undoes or repeats a drag.
        motion = ASSEMBLY_JOINT_KINDS | COMPONENT_PLACEMENT_KINDS
        old, new = previous['features'], source[-1]['features']
        pose_change = (old != new and [f for f in old if f['kind'] not in motion]
                       == [f for f in new if f['kind'] not in motion])
        target = FeatureGraph.from_data(source[-1], previous=current)
        self.install_parametric_graph(target, record=False, allow_empty=True, preserve_camera=pose_change,
                                      component_pose=pose_change)
        if self.current_part is None:
            visible = self.parametric_graph
            sketch_id = next((item.id for item in reversed(visible.features)
                              if item.kind == 'planar_sketch' and item.id in visible.results), None)
            if sketch_id:
                self.show_parametric_profiles(sketch_id)
        source.pop()
        destination.append(previous)

    def redo_solid(self):
        if self.interaction_locked:
            self.status_callback('Finish or cancel the current operation before changing model history.')
            return False
        if self.sketch_editing:
            return self._step_sketch_history(redo=True)
        if self.selecting_sketch_plane or self.pending_sketch:
            self.status_callback('Finish or cancel the current sketch before redo.')
            return False
        if self.parametric_graph is not None:
            if not self.graph_redo:
                self.status_callback("Nothing to redo.")
                return False
            self._restore_graph_edit(self.graph_redo, self.graph_undo)
            self.status_callback("Parametric edit redone.")
            return True
        if self.legacy_migration_redo is not None:
            graph = FeatureGraph.from_data(self.legacy_migration_redo)
            self.install_parametric_graph(graph, reset_history=True)
            self.legacy_migration_redo = None
            self.status_callback('Legacy model converted to a frozen parametric base.')
            return True
        entry = self.timeline.entries[self.timeline.cursor] if self.timeline.cursor < len(self.timeline.entries) else None
        auxiliary = entry is not None and self._removed_snapshot_object(entry) is not None
        if self.profiles and not auxiliary and (entry is None or entry['title'] != 'Delete body'):
            self.status_callback("Finish or cancel the current sketch before redoing a solid operation.")
            return False
        if not self.redo_stack:
            self.status_callback("Nothing to redo.")
            return False
        target = self.redo_stack[-1]
        current = self.current_part
        if not auxiliary:
            self._restore_result(target)
        self.redo_stack.pop()
        self.undo_stack.append(current)
        self.timeline.redo()
        self.sync_project_removals()
        if auxiliary:
            self.plotter.render()
        self.timeline_callback()
        self.status_callback("Solid operation redone.")
        return True

    def display_result(self, part, *, fit_camera=True, component_pose=False):
        # Prepare the display mesh before committing or removing the existing scene.
        # A newly closed torus can cost tens of thousands of display triangles.
        # Use the converter's interactive angle on Delete, retaining chord
        # tolerance, face IDs and UVs. The exact solid is never simplified.
        angle = 0.1 if getattr(self, '_deleting_faces', False) else 0.05
        pv_mesh = topology = None
        if component_pose and self.current_part is not None and self._canonical_body_mesh is not None:
            from UI.model.posed_display_mesh import posed_display_mesh
            topology = self._cached_solid_topology()
            pv_mesh = posed_display_mesh(self.current_part, part, self._canonical_body_mesh,
                                        topology)
        if pv_mesh is None:
            topology = None
            pv_mesh = b123d_to_pro_mesh(part, 0.001, angle, capture_parameters=True)
        if (thread_scene := getattr(self, 'thread_scene', None)) is not None:
            thread_scene.clear()
        self._clear_cad_pick_caches()
        self._clear_sketch_spatial_actors()
        self.clear_scene_selection(render=False)
        self.current_part = part
        if topology is not None:
            # The pose transform verified every face and its body index.
            self._selection_body_groups = (part, *topology[1:])
        self.pending_sketch = False
        self.profile_selection_callback = None
        self.selecting_multiple_profiles = False
        for profile in self.profiles:
            self.plotter.remove_actor(profile["name"])
        self.profiles = []
        for edge_actor in self.sketch_edge_actors:
            self.plotter.remove_actor(edge_actor)
        self.sketch_edge_actors = []
        for sketch in self.sketchs_data.values():
            for tool in sketch["sketch_func"]:
                for point_actor in tool.render_obj["points"]:
                    self.plotter.remove_actor(point_actor)
        self.status_callback("Select a planar face to create another sketch.")

        for name in list(self.plotter.actors.keys()):
            if any(prefix in name for prefix in ["line_", "profile_", "point_", "sketch_grid"]):
                self.plotter.remove_actor(name)

        actor = self.plotter.add_mesh(
            pv_mesh,
            color=DEFAULT_BODY_COLOR,
            pbr=True,
            metallic=0.15,
            roughness=0.48,
            smooth_shading=True,
            show_edges=False,
            # ModelConverter already split sharp edges and attached point
            # normals. Do not have PyVista copy the mesh and repeat that pass.
            split_sharp_edges=False,
            name="main_part",
            reset_camera=False,
        )
        
        self._canonical_body_mesh = pv.wrap(actor.GetMapper().GetInput())

        # ФИКС КРАСНОЙ ГРАНИ: три строки которые решают всё
        actor.GetProperty().SetBackfaceCulling(False)
        actor.SetBackfaceProperty(None)
        self.plotter.renderer.SetTwoSidedLighting(True)
        
        if fit_camera:
            view_isometric(self.plotter, self.modeling_orientation, front=self.cube_front)
            self.plotter.reset_camera()
        else:
            self.refresh_camera_clipping()
            self.plotter.render()

    def on_cell_picked(self, picked_data):
        """Подсвечивает всю грань, к которой принадлежит выбранный треугольник"""
        if picked_data is None:
            return

        # 1. Узнаем ID грани, в которую мы попали
        cell_id = picked_data["orig_extract_id"]
        
        # Получаем меш детали
        main_mesh = self.plotter.actors["main_part"].mapper.dataset
        
        # Смотрим, к какой грани принадлежит этот треугольник
        clicked_face_id = main_mesh.cell_data["face_id"][cell_id]

        # 2. Находим ВСЕ треугольники этой грани
        mask = main_mesh.cell_data["face_id"] == clicked_face_id
        
        # 3. Извлекаем подмеш (только эту грань)
        face_mesh = main_mesh.extract_cells(np.where(mask)[0])

        # 4. Рисуем подсветку поверх основной детали
        self.plotter.remove_actor("face_highlight")
        highlight_actor = self.plotter.add_mesh(
            face_mesh,
            color="#95d5ff",      # Синяя подсветка как во Fusion
            opacity=0.6,
            smooth_shading=True,
            name="face_highlight",
            pickable=False        # Чтобы подсветка сама не "ловила" клики
        )
        
        # 5. Сохраняем выбранную грань для дальнейших операций
        self.selected_face_id = clicked_face_id
        
        highlight_actor.GetMapper().SetRelativeCoincidentTopologyPolygonOffsetParameters(-10, -10)
        
        # Сдвигаем на 0.02 мм, чтобы гарантированно не было пересечений под углом
        try:
            n = face_mesh.cell_normals[0]
            highlight_actor.SetPosition(n[0]*0.02, n[1]*0.02, n[2]*0.02)
        except: pass

        self.selected_face_id = clicked_face_id
        self.plotter.render()
        
    def activate_line_mode(self):
        line = Line(self.plotter, self.sketchs_data[self.activated_sketch_id], self)
        self.sketchs_data[self.activated_sketch_id]["sketch_func"].append(line)
        line.is_construction = self.construction_mode
        line.is_centerline = self.centerline_mode
        self.active_tool = line
        line.create_line()

    def activate_spline_mode(self, kind):
        sketch = self.get_current_sketch_data()
        if kind == 'conic':
            from UI.model.tools.Conic import Conic

            tool = Conic(self.plotter, sketch, self)
        elif kind in ('fit_spline', 'control_point_spline'):
            from UI.model.tools.PlanarSpline import PlanarSpline

            tool = PlanarSpline(self.plotter, sketch, self, kind)
        else:
            tool = Spline(self.plotter, sketch, self, kind)
        sketch['sketch_func'].append(tool)
        tool.is_construction = self.construction_mode
        self.active_tool = tool
        tool.start()
        
    def activate_circle_mode(self, *, diameter=False):
        circle = Circle(self.plotter, self.sketchs_data[self.activated_sketch_id], self, diameter=diameter)
        self.sketchs_data[self.activated_sketch_id]["sketch_func"].append(circle)
        circle.is_construction = self.construction_mode
        self.active_tool = circle
        circle.create_circle()

    def activate_curve_mode(self, *, tangent=False):
        from UI.model.tools.TangentArc import TangentArc

        tool_type = TangentArc if tangent else Curve
        curve = tool_type(self.plotter, self.sketchs_data[self.activated_sketch_id], self)
        self.sketchs_data[self.activated_sketch_id]["sketch_func"].append(curve)
        curve.is_construction = self.construction_mode
        self.active_tool = curve
        curve.create_curve()
        
    def activate_ellipse_arc_mode(self):
        ellipse_arc = Ellipse(self.plotter, self.sketchs_data[self.activated_sketch_id], self)
        self.sketchs_data[self.activated_sketch_id]["sketch_func"].append(ellipse_arc)
        ellipse_arc.is_construction = self.construction_mode
        self.active_tool = ellipse_arc
        ellipse_arc.create_arc()
    def activate_straight_shape(self, kind, sides=6):
        shape = StraightShape(self.plotter, self.get_current_sketch_data(), self, kind, sides)
        self.get_current_sketch_data()["sketch_func"].append(shape)
        shape.is_construction = self.construction_mode
        self.active_tool = shape
        shape.start()

    def activate_point_circle(self, mode):
        tool = PointCircle(self.plotter, self.get_current_sketch_data(), self, mode)
        self.get_current_sketch_data()["sketch_func"].append(tool)
        tool.is_construction = self.construction_mode
        self.active_tool = tool
        tool.create_circle()

    def activate_tangent_circle(self, count):
        from UI.model.tools.TangentCircle import TangentCircle

        self._prepare_named_sketch()
        result = self.history_edit_graph.results[self.history_edit_id]
        references = result.line_snaps[1]
        if len(references) < count:
            raise ValueError(f'This circle requires {count} straight sketch segments.')
        by_names = {reference.names: reference for reference in references}
        selected = {}
        for index, segment in self._history_segment_selection():
            if index < 0:
                continue
            ref = segment_reference(result.entities, index, segment)
            if ref is not None and ref[0] == 'line' and ref[1] in by_names:
                selected[ref[1]] = by_names[ref[1]]
        preselection = tuple(selected.values()) if len(selected) <= count else ()
        sketch = self.get_current_sketch_data()
        tool = TangentCircle(self.plotter, sketch, self, references, count, preselection)
        sketch['sketch_func'].append(tool)
        tool.is_construction = self.construction_mode
        self.active_tool = tool
        tool.create_circle()

    def activate_sketch_point(self):
        tool = SketchPoint(self.plotter, self.get_current_sketch_data(), self)
        self.get_current_sketch_data()["sketch_func"].append(tool)
        tool.is_construction = self.construction_mode
        self.active_tool = tool
        tool.start()

    def activate_slot(self, mode='center_to_center'):
        tool = Slot(self.plotter, self.get_current_sketch_data(), self, mode)
        self.get_current_sketch_data()["sketch_func"].append(tool)
        tool.is_construction = self.construction_mode
        self.active_tool = tool
        tool.start()

    def activate_center_arc(self):
        tool = CenterArc(self.plotter, self.get_current_sketch_data(), self)
        self.get_current_sketch_data()["sketch_func"].append(tool)
        tool.is_construction = self.construction_mode
        self.active_tool = tool
        tool.start()

    def activate_elliptical_arc(self):
        tool = EllipseArc(self.plotter, self.get_current_sketch_data(), self)
        self.get_current_sketch_data()["sketch_func"].append(tool)
        tool.is_construction = self.construction_mode
        self.active_tool = tool
        tool.create_arc()
        self.status_callback("Ellipse arc: select center, two axes, start and end.")
