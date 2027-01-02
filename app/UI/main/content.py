from typing import Union
from pathlib import Path
from functools import partial
from uuid import uuid4
import json

from PySide6 import QtWidgets, QtCore, QtGui
from pyvistaqt import QtInteractor
import pyvista as pv
import numpy as np
import vtk

from UI.main.icons import chrome_icon, tool_icon
from UI.main.parametric_sketch_dialog import ParametricSketchDialog
from UI.main.panel_inputs import PanelInputs
from UI.main.operation_panel import OperationPanel
from UI.main.sketch_tool_settings import SketchToolSettings
from UI.main.ribbon_group import RibbonGroup, highlight_ribbon_control, migrate_ribbon_command_pin
from UI.main.ribbon_group import CONSTRAINT_RIBBON_HELP
from UI.model.derive_solid import DERIVED_KINDS, DERIVE_KIND
from UI.model.mesh_component_motion import MESH_COMPONENT_POSE
from UI.model.derive_sketch import DERIVE_SKETCH_KIND
from UI.model.derive_parameters import PARAMETER_PIN_KIND
from UI.model.modeling_orientation import (DEFAULT_MODELING_ORIENTATION, standard_axes,
                                            validate_cube_front, validate_modeling_orientation, view_isometric)
from UI.main.navigation_cube import NavigationCube
from UI.main.camera_transition import CameraTransition
from UI.main.timeline_preview import TimelinePreview
from UI.main.marker_input import enable_marker_input
from UI.model.history_marker import begin_marker_edit, document_model, leave_marker_edit
from UI.main.timeline_timing_dialog import TimelineTimingDialog
from UI.main.timeline_find_dialog import TimelineFindDialog, timeline_search_rows
from UI.main.timeline_dependencies_dialog import TimelineDependenciesDialog
from UI.model.timeline_dependencies import describe_timeline_dependencies
from UI.model.timeline_timing import profile_timeline
from UI.main.mouse_navigation import MouseNavigation
from UI.main.mesh_export import save_mesh_command
from UI.main.capture_image import capture_image_command
from UI.main.scene_selection import SceneSelectionGesture
from UI.main.marking_menu import MarkingGesture
from UI.main.scene_context_menu import build_scene_context_menu, show_select_other, sketch_level_available
from UI.main.selection_summary import SelectionSummary, WorkGeometryFilterCheckBox
from UI.main.command_palette import CommandPalette
from UI.main.ribbon_overflow import RibbonOverflow
from UI.main.view_controls import ViewControls, cube_navigation_allowed
from UI.main.sketch_palette import PLANAR_ARC_COMMANDS, SketchPalette
from UI.main.chamfer_dialog import ChamferDialog
from UI.main.feature_editor import FeatureEditor
from UI.main.shell_dialog import ShellDialog
from UI.main.draft_dialog import DraftDialog
from UI.main.timeline_widget import (ERROR_ROLE, FILTER_HIDDEN_ROLE, GROUP_ROLE, GROUP_STATUS_ROLE, INACTIVE_ROLE,
                                     START_ROLE, WARNING_ROLE, TimelineList, TimelineScrollRail, timeline_control_icon)
from UI.main.document_tabs import DocumentTabBar, Documents
from UI.main.project_data_panel import ProjectDataPanel
from UI.main.preferences import PreferencesDialog, preference_values
from UI.main.shell_language import ShellLanguage
from UI.main.selection_sets import SelectionSets
from UI.main.select_named import select_named_command
from UI.main.select_boundary import select_boundary_command
from UI.main.seed_boundary import select_seed_boundary
from UI.main.workspace_controls import ViewportNavigation, chrome_button
from UI.main.document_recovery import DocumentRecovery
from UI.main.interference_dialog import InterferenceDialog
from UI.main.mass_controller import MassController
from UI.main.mass_dialog import MassDialog
from UI.main.surface_controller import SurfaceController
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.main.surface_dialog import SurfaceDialog
from UI.main.tolerant_stitch_dialog import TolerantStitchDialog
from UI.main.closed_stitch_dialog import ClosedStitchDialog
from UI.main.point_patch_dialog import PointPatchDialog, TwoPointPatchDialog
from UI.main.unstitch_surface_dialog import UnstitchSurfaceDialog
from UI.main.stitch_surface_dialog import OpenShellStitchDialog, StitchSurfaceDialog
from UI.main.trim_surface_dialog import RestoreOuterTrimDialog, SplitTrimDialog, TrimSurfaceDialog
from UI.main.sweep_surface_dialog import ArcSweepSurfaceDialog, LoftSurfaceDialog, SweepSurfaceDialog
from UI.main.extend_opposite_dialog import ExtendOppositeDialog
from UI.main.offset_surface_dialog import (ConicalExtendDialog, ConicalOffsetDialog, RoundThickenDialog, SphericalOffsetDialog, ToroidalOffsetDialog, ToroidalThickenDialog, SphericalExtendDialog, CylindricalExtendDialog, CylindricalOffsetDialog, CylindricalThickenDialog, ExtendSurfaceDialog, ExtrudeSurfaceDialog,
                                    OffsetSurfaceDialog, RevolveSurfaceDialog)
from UI.main.thicken_surface_dialog import ThickenSurfaceDialog
from UI.main.solid_detail_dialog import SolidDetailDialog, TITLES as SOLID_DETAIL_TITLES
from UI.main.press_pull_picker import PressPullPicker
from UI.main.appearance_dialog import AppearanceDialog
from UI.main.measure_dialog import MeasureDialog
from UI.main.measure_overlay import MeasureOverlay
from UI.main.mesh_import_dialog import MeshImportDialog
from UI.main.mesh_publication import publish_mesh_collection
from UI.main.mesh_properties_dialog import MeshPropertiesDialog
from UI.main.mesh_repair_dialog import MeshRepairDialog
from UI.main.mesh_scene import MeshScene
from UI.main.physical_material_dialog import PhysicalMaterialDialog
from UI.main.section_controller import SectionController
from UI.main.canvas_image import CanvasController
from UI.main.section_dialog import SectionDialog
from UI.main.sketch_text_dialog import SketchTextDialog
from UI.main.spatial_sketch_dialog import SpatialSketchDialog
from UI.main.reference_repair_dialog import ReferenceRepairDialog, failed_selections, reference_slots
from UI.main.thin_chain_review_dialog import ThinChainReviewDialog
from UI.model.thin_chain_review import prepare_thin_chain_review
from UI.main.feature_pattern_dialog import FeaturePatternDialog
from UI.main.path_pattern_dialog import PathPatternDialog
from UI.main.isocurve_dialog import IsocurveDialog
from UI.model.path_pattern import PATH_PATTERN_KINDS
from UI.main.plane_along_path_dialog import (
    PlaneAlongClosedPathDialog,PlaneAlongPathDialog,PointAlongClosedPathDialog,PointAlongPathDialog,
)
from UI.main.sketch_guide import SKETCH_SHORTCUTS, SPLINE_TOOLS, drawing_hint, finishable_drawing
from UI.main.sketch_trim_gesture import SketchTrimGesture
from UI.main.sketch_line_gesture import SketchLineGesture
from UI.main.sketch_precision_editor import SketchPrecisionEditor, SketchSnapHint
from UI.main.sketch_dimension_editor import SketchDimensionEditor
from UI.main.extrude_dialog import ExtrudeDialog, RevolveDialog, PrimitiveDialog, TransformDialog, SolidFeatureDialog
from UI.main.combine_dialog import CombineDialog
from UI.main.split_body_dialog import SplitBodyDialog
from UI.main.split_face_dialog import SplitFaceDialog
from UI.main.sweep_dialog import SweepDialog
from UI.main.pipe_dialog import PipeDialog
from UI.main.loft_dialog import LoftDialog
from UI.model.ActionManager import ActionManager
from UI.model.body_appearance import DEFAULT_BODY_OPACITY, MIN_BODY_OPACITY
from UI.main.export_dialog import export_file
from UI.main.step_export import export_step_command
from UI.model.sketch_dxf import DXF_SKETCH_KINDS, import_sketch_dxf
from UI.main.sketch_dxf_export import save_sketch_dxf_command
from UI.model.solid_operations import import_iges_body
from UI.model.snapshot import save_snapshot, validate_display_name
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.direct_model_cut import analyze_direct_model_cut, convert_to_direct_model
from UI.model.document_units import LENGTH_UNITS
from UI.model.document_mesh import MeshBody, mesh_document, read_mesh
from UI.model.mesh_repair import clean_mesh_copy
from UI.model.closed_surface_stitch import CLOSED_STITCH_KIND, closed_stitch_surface_ids
from UI.model.trim_extrusion_round_slot import TRIM_EXTRUSION_ROUND_SLOT_KIND
from UI.model.parametric_surface_extension import EXTEND_PARAMETRIC_SURFACE_KIND, TRIM_PARAMETRIC_SURFACE_KIND
from UI.model.polygonal_spline_range import POLYGON_SPLINE_SIDE_KIND
from UI.model.bezier_polygon_continuation import BEZIER_POLYGON_CONTINUE_KIND
from UI.model.split_projected_spline import SPLIT_PROJECTED_SPLINE_INNER, SPLIT_PROJECTED_SPLINE_KIND
from UI.model.trim_polynomial_spline_concave import CONCAVE_SPLINE_TRIM_KIND
from UI.model.trim_polynomial_spline_conic import CONIC_SPLINE_TRIM_KIND
from UI.model.trim_polynomial_spline_polygon import TRIM_POLYNOMIAL_POLYGON_KIND
from UI.model.polygonal_spline_offset import POLYGON_SPLINE_OFFSET_KIND
from UI.model.cylindrical_surface_extend import cylindrical_extend_rims, cylindrical_extension_band
from UI.model.cylindrical_surface_offset import cylindrical_rectangle, cylindrical_solid_reference
from UI.model.cylindrical_surface_thicken import (CYLINDRICAL_THICKEN_CUT_KIND, CYLINDRICAL_THICKEN_KIND, CYLINDRICAL_THICKEN_KINDS,
                                               SYMMETRIC_CYLINDRICAL_THICKEN_KIND, cylindrical_thicken_source)
from UI.model.surface_body import (BOUNDARY_PATCH_KIND, CONE_OFFSET_KIND, CONE_EXTEND_KIND, SPHERE_EXTEND_KIND, CYLINDER_EXTEND_KIND, CYLINDER_OFFSET_KIND, EXTEND_OPPOSITE_SURFACE_KIND, EXTEND_HINGED_SURFACE_KIND, EXTEND_SURFACE_KIND, EXTRUDE_SURFACE_KIND, LOFT_SURFACE_KIND,
                                   OPEN_SHELL_STITCH_KIND, PATCH_KIND, PLANAR_STITCH_KIND, POINT_PATCH_KIND,
                                   RESTORE_OUTER_TRIM_KIND, REVOLVE_SURFACE_KIND, SURFACE_KIND, SPLIT_TRIM_SURFACE_KIND, SWEEP_ARC_SURFACE_KIND, SWEEP_SURFACE_KIND,
                                   ROUND_THICKEN_KIND, SPHERE_OFFSET_KIND, THICKEN_KIND, TORUS_OFFSET_KIND, TORUS_SECTOR_KIND,
                                   TORUS_EXTEND_KIND, TORUS_THICKEN_KIND, TOLERANT_OPEN_SHELL_KIND, TRIM_SURFACE_KIND, SOLID_TRIM_SURFACE_KIND, TWO_POINT_PATCH_KIND,
                                   UNSTITCH_SURFACE_KIND, UNTRIM_KIND, SewnSurfaceBody, SurfaceBody,
                                   boundary_patch_references, interior_patch_point_id, interior_patch_two_ids, rectangular_surface_edges,
                                   planar_extend_edge_references, planar_face_reference, planar_internal_trims,
                                   planar_stitch_second_id,
                                   resolve_planar_extend_edge, resolve_surface_extrusion_segment, SPLINE_SURFACE_EXTRUDE,
                                   surface_loft_orientation, surface_loft_section, surface_revolution_segment,
                                   surface_sweep_path, trim_surface_profile, unstitch_surface_face)
from UI.model.geometry_references import make_reference
from UI.model.measurement import measure_face, measure_model, measure_edges
from UI.model.measure_selection import visible_profile_actors
from UI.model.scene_selection_filters import WORK_GEOMETRY_TYPES, load_scene_filter_state, save_scene_filter_state
from UI.model.profiles import sketch_edges
from UI.main.ActionManager import ActionManagerUI

class LayoutManager:
    
    def __init__(self, window: QtWidgets.QMainWindow, central_widget: QtWidgets.QWidget):
        self.tool_tabs_widgets = {}
        self.command_actions = {}
        self.sketch_shortcuts = []
        self.global_actions = []
        self.document_path = None
        self.timeline_preview = None
        self._insert_sketch_return = None
        self.timeline_groups = []
        self.window = window
        self.central_widget = central_widget
        self.settings = QtCore.QSettings('FluentCAD', 'FluentCAD')
        self.preferences = preference_values(self.settings)
        self.default_document_units = self.preferences['units']
        self.theme_mode = self.preferences['theme']
        self.main_layout = self.get_main_layout()
        self.plotter: Union[QtInteractor, pv.Plotter] = None 
        self.action_manager = ActionManager(self.plotter)
        self.action_manager.document_units = self.default_document_units
        manager = self.action_manager
        manager.scene_filters, manager.scene_work_geometry_types = load_scene_filter_state(self.settings)
        priority = self.settings.value('selection/priority', 'auto', type=str)
        if priority in ('auto', 'component', 'body', 'face', 'edge', 'vertex'):
            self.action_manager.scene_priority = priority
        shape = self.settings.value('selection/shape', 'window', type=str)
        if shape in ('window', 'lasso', 'paint'):
            self.action_manager.selection_shape = shape
        self.action_manager.status_callback = self.report_status
        self.action_manager.sketch_activity_callback = self.update_tool_state
        self.action_manager.stop_drawing_for_history = lambda: self.disable_active_tool(cancel_drawing=True)
        self.action_manager.thin_chain_sketch_review = lambda error: self.offer_reference_repair(error, finish_sketch=True)
        self.add_workspace()
        self.add_3d_viewport()
        self.mesh_scene = MeshScene(self.plotter)
        self.action_manager.project_selection.mesh_scene = self.mesh_scene
        self.model_browser.external_source_settings = self.settings
        self.model_browser.enable_body_ownership_drag(allowed=self._direct_model_allowed,
                                                      commit=self.commit_body_ownership_drag)
        self.model_browser.mesh_visibility_requested.connect(self.set_mesh_visibility)
        self.model_browser.mesh_group_visibility_requested.connect(self.set_mesh_group_visibility)
        self.model_browser.body_visibility_changed.connect(self.sync_mesh_component_frames)
        self.surface_body_scene = SurfaceBodyScene(self.plotter)
        self.action_manager.project_selection.surface_scene = self.surface_body_scene
        self.model_browser.surface_body_visibility_requested.connect(self.set_surface_body_visibility)
        self.action_manager.sketch_annotations_callback = self.model_browser.set_sketch_annotations
        self.action_manager.sketch_pointer_callback = self.sketch_precision.cursor_changed
        self.action_manager.sketch_snap_hint_callback = self.sketch_snap_hint.show_snap
        self.panel_inputs = PanelInputs(self)
        self.setup_cad_viewport()
        from UI.main.viewport_panel_visibility import ViewportPanelVisibility
        self.viewport_panels = ViewportPanelVisibility(self)
        self.selection_sets = SelectionSets(self)
        self.view_controls = ViewControls(self)
        self.section_analysis = SectionController(self)
        self.canvas_images = CanvasController(self)
        self.mass_analysis = MassController(self)
        self.surface_analysis = SurfaceController(self)
        self.action_manager.section_obscures_pick = self.section_analysis.visual.obscures_pick
        grid_menu = self.navigation_grid_menu
        grid_menu.addAction(self.view_controls.grid_action)
        self.view_controls.grid_lock_action = grid_menu.addAction('Layout Grid Lock')
        self.view_controls.grid_lock_action.setCheckable(True)
        self.view_controls.grid_lock_action.triggered.connect(self.view_controls.set_grid_lock)
        grid_menu.aboutToShow.connect(self.view_controls.sync_grid_lock_menu)
        self.add_navigation_snap_actions()
        self.view_controls.incremental_move_action = grid_menu.addAction('Incremental Move')
        self.view_controls.incremental_move_action.setCheckable(True)
        self.view_controls.incremental_move_action.triggered.connect(self.view_controls.set_incremental_move)
        grid_menu.aboutToShow.connect(self.view_controls.sync_move_increment_action)
        grid_menu.addSeparator()
        grid_menu.addAction('Grid Settings…', self.view_controls.edit_grid_settings)
        grid_menu.addAction('Set Increments…', self.view_controls.edit_move_increments)
        grid_menu.addSeparator()
        grid_menu.addAction(self.view_controls.axes_action)
        self.add_style()
        QtGui.QGuiApplication.styleHints().colorSchemeChanged.connect(self.system_theme_changed)
        self.action_manager.update_plotter(self.plotter)
        self.mouse_navigation = MouseNavigation(
            self.plotter, self.action_manager, camera_edit=self.action_manager.defer_camera_clipping,
            fit_view=self.command_actions['fit'].trigger,
            pivot_shortcut_enabled=lambda: self.timeline_preview is None and not self.ribbon_session(),
        )
        self.mouse_navigation.mode_changed.connect(self.sync_navigation_mode)
        navigation_press = self.mouse_navigation.reserves_mouse_press
        from UI.main.component_capture import ComponentCapture
        self.component_capture = ComponentCapture(self.plotter)
        self.scene_selection = SceneSelectionGesture(
            self.plotter, self.action_manager, select_other=lambda pos: show_select_other(self, pos),
            begin_component_drag=self.begin_component_canvas_drag, navigation_press=navigation_press,
        )
        self.sketch_line_gesture = SketchLineGesture(self.plotter, self.action_manager,
                                                     self.scene_selection._display_point,
                                                     navigation_press=navigation_press)
        self.sketch_trim_gesture = SketchTrimGesture(self.plotter, self.action_manager,
                                                     self.scene_selection._display_point,
                                                     navigation_press=navigation_press)
        self.marking_gesture = MarkingGesture(self.plotter, lambda pos: build_scene_context_menu(self, pos),
                                              enabled=lambda: self.timeline_preview is None,
                                              has_sketch_level=lambda: sketch_level_available(self),
                                              navigation_press=navigation_press)
        self.action_manager_ui = ActionManagerUI(self.tool_tabs_widgets)
        self.action_manager.timeline_callback = self.refresh_timeline
        self.refresh_timeline()
        self.shortcuts = []
        self.shortcut_registry = {}
        escape = self.register_shortcut('Cancel', 'Escape', self.cancel_selection)
        self.escape_shortcut = escape
        self.shortcuts.append(escape)
        for key in ('Return', 'Enter'):
            shortcut = self.register_shortcut(f'Confirm drawing ({key})', key, self.confirm_sketch_input,
                                              parent=self.plotter)
            shortcut.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
            self.shortcuts.append(shortcut)
        self.register_sketch_tool_shortcuts()
        self.register_design_shortcuts()
        self.register_repeat_shortcut()
        self.register_visibility_shortcut()
        self.register_constraint_delete_shortcut()
        self.register_sketch_clipboard_shortcuts()
        self.register_component_clipboard_shortcuts()
        self.update_tool_state()
        self.register_model_history_shortcuts()
        self.register_compute_shortcut()
        view_names = ("top", "bottom", "front", "back", "right", "left", "isometric")
        for index, name in enumerate(view_names, 1):
            shortcut = self.register_shortcut(f'{name.title()} view', f'Ctrl+Alt+{index}',
                                              lambda view=name: self.set_standard_view(view))
            self.shortcuts.append(shortcut)
        for name, key, callback in (('Open Project', 'Ctrl+O', self.command_actions['open'].trigger),
                              ('Save Project', 'Ctrl+S', self.command_actions['save'].trigger),
                              ('New Project', 'Ctrl+N', lambda: self.documents.new()),
                              ('Close document tab', 'Ctrl+W', lambda: self.documents.close(self.documents.index)),
                              ('Previous document', 'Ctrl+Shift+Tab', lambda: self.document_tabs.setCurrentIndex(
                                  (self.document_tabs.currentIndex() - 1) % self.document_tabs.count())),
                              ('Next document', 'Ctrl+Tab', lambda: self.document_tabs.setCurrentIndex(
                                  (self.document_tabs.currentIndex() + 1) % self.document_tabs.count())),
                              ('Toggle browser', 'Ctrl+Alt+B', self.browser_toggle.toggle),
                              ('Toggle Data Panel', 'Ctrl+Alt+P', self.data_panel_toggle.toggle),
                              ('Toggle ViewCube', 'Ctrl+Alt+V', self.toggle_view_cube),
                              ('Toggle navigation', 'Ctrl+Alt+N', self.toggle_navigation),
                              ('Full Screen', 'F11', self.view_controls.full_screen.toggle),
                              ('Reset layout', 'Ctrl+Alt+R', self.reset_workspace_layout)):
            shortcut = self.register_shortcut(name, key, callback)
            self.shortcuts.append(shortcut)
        self.register_file_save_shortcuts()
        self.register_export_shortcut()
        self.recovery = DocumentRecovery(window, self.document_fingerprint, self.write_document_snapshot,
                                         self.report_status)
        self.default_recovery_directory = self.recovery.directory
        self.default_font_size = max(8., self.window.font().pointSizeF())
        self.shell_language = ShellLanguage(self)
        self.documents = Documents(self, self.document_tabs)
        from UI.main.offline_document_recovery import desktop_offline_recovery

        self.recovery.offline_route = lambda: desktop_offline_recovery(self)
        self.recovery.translate = lambda message: self.shell_language.text(message)
        if self.documents.project_offline():
            self.documents.start.refresh()
        self.view_controls.bind_viewport_layout()
        find_feature = self.register_shortcut('Find Feature in Timeline', 'Ctrl+F',
                                              self.find_timeline_feature, parent=self.timeline_widget)
        find_feature.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
        self.shortcuts.append(find_feature)
        self.register_ribbon_command_shortcuts()

        self.apply_preferences(self.preferences, {}, persist=False)

    def register_compute_shortcut(self):
        action = self.command_actions['compute_all']
        shortcut = self.register_shortcut('Compute All', 'Ctrl+B', action.trigger)
        action.setProperty('shortcutLabel', shortcut.key().toString(QtGui.QKeySequence.NativeText))
        self.shortcuts.append(shortcut)

    def register_design_shortcuts(self):
        bindings = [('Extrude', 'E', self.command_actions['extrude'].trigger),
                    ('Hole', 'H', self.command_actions['hole'].trigger),
                    ('Press Pull', 'Q', self.command_actions['press_pull'].trigger),
                    ('Fillet', 'F', self.open_model_fillet),
                    ('Move / Copy', 'M', self.open_move_copy),
                    ('Appearance', 'A', self.open_appearance),
                    ('Display Mesh Face Groups', 'Shift+F', lambda: self.mesh_commands.toggle_group_display()),
                    ('Component Color Cycling', 'Shift+N', lambda: self.view_controls.toggle_component_color_cycling()),
                    ('As-Built Rigid Joint', 'Shift+J', self.shortcut_as_built_joint),
                    ('Measure', 'I', self.command_actions['inspect'].trigger),
                    ('Fit', 'F6', self.command_actions['fit'].trigger),
                    ('Find a command', 'S', self.show_command_search),
                    ('Window Selection', '1', lambda: self.use_selection_shape('window')),
                    ('Freeform Selection', '2', lambda: self.use_selection_shape('lasso')),
                    ('Paint Selection', '3', lambda: self.use_selection_shape('paint'))]
        for name, key, callback in bindings:
            shortcut = self.register_shortcut(name, key, callback, parent=self.plotter)
            shortcut.setContext(QtCore.Qt.WidgetShortcut if name == 'Display Mesh Face Groups'
                                else QtCore.Qt.WidgetWithChildrenShortcut)
            self.shortcuts.append(shortcut)
            action_key = {'Fillet': 'fillet_selected', 'Press Pull': 'press_pull', 'Appearance': 'appearance',
                          'Display Mesh Face Groups': 'mesh_display_groups'}.get(name)
            if action_key is not None and (action := self.command_actions.get(action_key)) is not None:
                action.setProperty('shortcutLabel', shortcut.key().toString(QtGui.QKeySequence.NativeText))
            if name == 'Move / Copy':
                for action in self.move_commands():
                    action.setProperty('shortcutLabel', shortcut.key().toString(QtGui.QKeySequence.NativeText))

    def register_repeat_shortcut(self):
        shortcut = self.register_shortcut('Repeat Last Command', 'Space', self.repeat_last_command,
                                          parent=self.plotter)
        # Don't consume Space in editor inputs or the Browser.
        shortcut.setContext(QtCore.Qt.WidgetShortcut)
        self.repeat_shortcut = shortcut
        self.refresh_repeat_shortcut()

    def repeatable_command(self):
        action = getattr(self, 'last_ribbon_action', None)
        manager = self.action_manager
        if (action is None or not action.isEnabled() or manager.interaction_locked
                or self.last_ribbon_sketch != manager.sketch_editing
                or getattr(self, 'timeline_preview', None) is not None
                or getattr(manager, 'viewport_navigation_mode', None)
                or self.ribbon_session() is not None):
            return None
        key = action.property('commandId') or action.property('toolKey') or ''
        return action if not self.command_unavailable(key, action) else None

    def repeat_last_command(self):
        if (action := self.repeatable_command()) is not None:
            action.trigger()

    def refresh_repeat_shortcut(self):
        if (shortcut := getattr(self, 'repeat_shortcut', None)) is not None:
            shortcut.setEnabled(self.preferences.get('space_repeats_command', False))

    def move_commands(self):
        if (solid := self.command_actions.get('move')) is not None:
            yield solid
        tab = getattr(self, 'tool_tabs_widgets', {}).get('sketch')
        if tab is not None:
            yield from (action for action in tab.findChildren(QtGui.QAction)
                        if action.property('commandId') == 'move')

    def open_move_copy(self):
        manager = self.action_manager
        if manager.interaction_locked or manager.selecting_sketch_plane:
            return
        if manager.sketch_editing:
            solid = self.command_actions.get('move')
            sketch = next((action for action in self.move_commands() if action is not solid), None)
            if sketch is not None:
                sketch.trigger()
        elif not manager.pending_sketch:
            self.command_actions['move'].trigger()

    def open_model_fillet(self):
        manager = self.action_manager
        if not (manager.interaction_locked or manager.sketch_editing or manager.pending_sketch
                or manager.selecting_sketch_plane):
            self.command_actions['fillet_selected'].trigger()

    def register_constraint_delete_shortcut(self):
        from UI.main.canvas_delete import CanvasDelete

        shortcut = self.register_shortcut('Delete selected sketch constraints', 'Delete',
                                          self.delete_canvas_selection, parent=self.plotter)
        shortcut.setContext(QtCore.Qt.WidgetShortcut)
        self.shortcuts.append(shortcut)
        self._canvas_delete = CanvasDelete(self, shortcut)

    def delete_canvas_selection(self):
        manager = self.action_manager
        if manager.interaction_locked or getattr(getattr(self, 'panel_inputs', None), 'active_dialog', None):
            return False
        if manager.sketch_editing:
            return self.delete_selected_sketch_item()
        from UI.main.smart_delete import delete_selected_faces
        return delete_selected_faces(self)

    def remove_feature(self):
        from UI.main.smart_delete import delete_selected_faces
        return delete_selected_faces(self, whole=True)

    def delete_selected_sketch_item(self):
        manager = self.action_manager
        selection = manager.history_selection_items
        indices = [index for kind, index in selection if kind == 'constraint']
        if indices:
            return manager.delete_history_constraints(indices)
        if len(selection) == 1 and selection[0][0] == 'entity' and manager.history_edit_graph is not None:
            from UI.model.sketch_delete_curve import native_delete_supported
            feature = next(item for item in manager.history_edit_graph.features if item.id == manager.history_edit_id)
            index = selection[0][1]
            if native_delete_supported(feature.parameters['entities'][index]):
                return self.delete_history_sketch_curve(index)
        return manager.delete_history_constraints()

    def delete_history_sketch_curve(self, entity_index):
        from UI.model.sketch_delete_curve import plan_curve_deletion
        from UI.model.sketch_dimensions import DIMENSION_NAMES
        manager = self.action_manager
        if (not manager.sketch_editing or manager.history_edit_id is None or manager.sketch_modifier is not None
                or manager.active_tool is not None or manager.interaction_locked):
            return False
        original, sketch_id = manager.history_edit_graph, manager.history_edit_id
        try:
            plan = plan_curve_deletion(original, sketch_id, entity_index)
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return False
        count = len(plan.removed)
        prompt = f'Delete the selected {plan.kind}?'
        if count:
            labels = [DIMENSION_NAMES.get(item['kind'], item['kind'].replace('_', ' ').title())
                      for item in plan.removed]
            summary = ', '.join(labels[:6]) + ('…' if count > 6 else '')
            prompt += f'\n\nThis also removes {count} dependent dimensions or constraints: {summary}.'
        prompt += '\n\nOther sketch geometry will stay in place.'
        buttons = QtWidgets.QMessageBox
        if buttons.question(self.window, 'Delete sketch curve', prompt, buttons.Yes | buttons.Cancel,
                            buttons.Cancel) != buttons.Yes:
            return False
        if manager.history_edit_graph is not original or manager.history_edit_id != sketch_id:
            self.report_status('The sketch changed. Select the curve and try again.')
            return False
        manager.record_sketch_constraint_change(plan.graph)
        manager.history_edit_graph = plan.graph
        manager.history_selection = None
        manager.render_history_sketch()
        self.report_status('Sketch curve deleted.')
        return True

    def register_sketch_clipboard_shortcuts(self):
        self._sketch_clipboard_snapshot = None
        for name, key, callback in (
                ('Sketch: Copy geometry', 'Ctrl+C', self.copy_sketch_geometry),
                ('Sketch: Paste geometry', 'Ctrl+V', self.paste_sketch_geometry)):
            shortcut = self.register_shortcut(name, key, callback, parent=self.plotter)
            # Do not intercept copy/paste in argument or dimension text fields.
            shortcut.setContext(QtCore.Qt.WidgetShortcut)
            self.shortcuts.append(shortcut)

    def register_component_clipboard_shortcuts(self):
        from UI.main.linked_component_commands import clipboard_occurrence, copy_component, paste_component

        self._component_clipboard = None
        self.model_browser.component_clipboard_available = lambda: clipboard_occurrence(self) is not None
        for name, key, callback in (
                ('Component: Copy', 'Ctrl+C', copy_component), ('Component: Paste', 'Ctrl+V', paste_component)):
            shortcut = self.register_shortcut(name, key, lambda command=callback: command(self),
                                              parent=self.model_browser)
            shortcut.setContext(QtCore.Qt.WidgetShortcut)
            self.shortcuts.append(shortcut)

    def sketch_clipboard_payload(self):
        from UI.model.sketch_clipboard import MIME
        snapshot = self._sketch_clipboard_snapshot
        data = QtGui.QGuiApplication.clipboard().mimeData()
        return (snapshot[1] if snapshot and data is not None and data.hasFormat(MIME)
                and bytes(data.data(MIME)) == snapshot[0] else None)

    def copy_sketch_geometry(self, *, independent_blend=False):
        if not self.action_manager.sketch_editing:
            return False
        from uuid import uuid4
        from UI.model.sketch_clipboard import MIME
        try:
            payload = self.action_manager.copy_sketch_geometry(independent_blend=independent_blend)
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return False
        # The clipboard carries a token. The editable snapshot stays in this
        # app session and is available across document tabs, not other apps.
        token = uuid4().hex.encode('ascii')
        data = QtCore.QMimeData()
        data.setData(MIME, token)
        self._sketch_clipboard_snapshot = token, payload
        QtGui.QGuiApplication.clipboard().setMimeData(data)
        message = 'Blend copied as an independent curve.' if independent_blend else 'Sketch geometry copied.'
        if payload.omitted_constraints:
            message += ' External or unsupported constraints were left behind.'
        self.report_status(message)
        return True

    def paste_sketch_geometry(self, *, cursor=None):
        if not self.action_manager.sketch_editing:
            return False
        payload = self.sketch_clipboard_payload()
        if payload is None:
            self.report_status('Copy sketch geometry in this FluentCAD session first.')
            return False
        try:
            self.action_manager.paste_sketch_geometry(payload, cursor)
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return False
        self.report_status('Sketch geometry pasted.')
        return True

    def register_visibility_shortcut(self):
        canvas = self.register_shortcut('Toggle Visibility', 'V', self.toggle_selected_visibility,
                                        parent=self.plotter)
        canvas.setContext(QtCore.Qt.WidgetShortcut)
        browser = QtGui.QShortcut(canvas.key(), self.model_browser)
        browser.setContext(QtCore.Qt.WidgetShortcut)
        browser.setAutoRepeat(False)
        browser.activated.connect(lambda: self.toggle_selected_visibility(from_browser=True))
        self.browser_visibility_shortcut = browser
        self.shortcuts.extend((canvas, browser))

    def toggle_view_cube(self):
        if (panels := getattr(self, 'viewport_panels', None)) is not None:
            panels.toggle('cube')
            return
        self.navigation_cube.setVisible(self.navigation_cube.isHidden())
        self.operation_panel.queue_reposition()
        if (palette := getattr(self, 'sketch_palette', None)) is not None:
            palette.reposition()

    def use_selection_shape(self, shape):
        self.action_manager.selection_shape = shape
        self.settings.setValue('selection/shape', shape)
        self.action_manager.clear_scene_hover()

    def register_sketch_tool_shortcuts(self):
        for command, key in SKETCH_SHORTCUTS.items():
            action = self.sketch_actions[command]
            name = self.sketch_shortcut_name(action)
            shortcut = self.register_shortcut(name, key, action.trigger, parent=self.plotter)
            shortcut.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
            action.setProperty('shortcutLabel', shortcut.key().toString(QtGui.QKeySequence.NativeText))
            self.sketch_shortcuts.append(shortcut)
        construction = self.register_shortcut('Sketch: Normal / Construction', 'X',
                                              self.toggle_sketch_construction, parent=self.plotter)
        construction.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
        self.sketch_shortcuts.append(construction)

    def register_model_history_shortcuts(self):
        for name, key, redo in (('Undo', 'Ctrl+Z', False), ('Redo', 'Ctrl+Y', True),
                                ('Redo (alternate)', 'Ctrl+Shift+Z', True)):
            shortcut = self.register_shortcut(name, key, lambda redo=redo: self.apply_model_history(
                redo=redo, from_shortcut=True))
            self.shortcuts.append(shortcut)

    def apply_model_history(self, *, redo=False, from_shortcut=False):
        if from_shortcut:
            from UI.main.history_shortcut_context import route_focused_editor_history

            if route_focused_editor_history(redo=redo):
                return True
        if (getattr(getattr(self, 'panel_inputs', None), 'active_dialog', None) is not None
                or getattr(self, 'timeline_preview', None) is not None):
            self.report_status('Finish or cancel the current operation before changing model history.')
            return False
        manager = self.action_manager
        return manager.redo_solid() if redo else manager.undo_solid()

    def register_export_shortcut(self):
        action = self.command_actions['export']
        default = 'Ctrl+E'
        # Existing installations may have assigned this key to another tool.
        key = self.settings.value('shortcuts/Export', default, type=str)
        if key and not self.settings.contains('shortcuts/Export'):
            occupied = {shortcut.key().toString(QtGui.QKeySequence.PortableText)
                        for shortcut, _ in self.shortcut_registry.values()}
            if key in occupied or any(self.settings.value(k, '', type=str) == key for k in self.settings.allKeys()
                                      if k.startswith('shortcuts/')):
                key = ''
        shortcut = self.register_shortcut('Export', default, action.trigger, binding=key)
        self.shortcuts.append(shortcut)
        # Display the binding in File. Only QShortcut handles the window.
        action.setShortcutContext(QtCore.Qt.WidgetShortcut)
        action.setShortcut(shortcut.key())
        action.setProperty('shortcutLabel', shortcut.key().toString(QtGui.QKeySequence.NativeText))

    def register_file_save_shortcuts(self):
        from UI.main.file_save_shortcuts import FILE_SAVE_ACTIONS, FILE_SAVE_DEFAULTS, file_save_bindings

        for name, binding in file_save_bindings(self.settings).items():
            action = self.command_actions[FILE_SAVE_ACTIONS[name]]
            shortcut = self.register_shortcut(name, FILE_SAVE_DEFAULTS[name], action.trigger, binding=binding)
            action.setProperty('shortcutLabel', shortcut.key().toString(QtGui.QKeySequence.NativeText))
            self.shortcuts.append(shortcut)

    def register_shortcut(self, name, default, callback, *, parent=None, binding=None):
        stored = self.settings.value(f'shortcuts/{name}', default, type=str) if binding is None else binding
        shortcut = QtGui.QShortcut(QtGui.QKeySequence.fromString(stored, QtGui.QKeySequence.PortableText),
                                   parent if parent is not None else self.window)
        shortcut.setAutoRepeat(False)
        shortcut.activated.connect(callback)
        self.shortcut_registry[name] = shortcut, default
        return shortcut

    @staticmethod
    def sketch_shortcut_name(action):
        return 'Sketch: ' + (action.property('shellOriginal') or action.text())

    def register_ribbon_command_shortcuts(self):
        from UI.main.ribbon_shortcut_registry import RibbonShortcutRegistry

        self.ribbon_shortcuts = RibbonShortcutRegistry(self)
        self.ribbon_shortcuts.initialize()

    def ribbon_shortcut_display(self, name):
        registry = getattr(self, 'ribbon_shortcuts', None)
        return registry.display_label(name) if registry is not None else None

    def refresh_ribbon_shortcuts(self, *, force=False):
        if (registry := getattr(self, 'ribbon_shortcuts', None)) is not None:
            registry.refresh(force=force)

    def ribbon_shortcut_binding(self, action, *, include_generic=True):
        registry = getattr(self, 'shortcut_registry', {})
        key = action.property('commandId')
        if not key:
            return None
        if key == 'move':
            name = 'Move / Copy'
        elif action.property('sketchRibbonCommand') and key in SKETCH_SHORTCUTS:
            name = self.sketch_shortcut_name(action)
        elif not action.property('sketchRibbonCommand'):
            name = {'extrude': 'Extrude', 'hole': 'Hole', 'press_pull': 'Press Pull',
                    'fillet_selected': 'Fillet', 'appearance': 'Appearance', 'inspect': 'Measure',
                    'fit': 'Fit', 'compute_all': 'Compute All', 'export': 'Export',
                    'mesh_display_groups': 'Display Mesh Face Groups',
                    'rigid_joint_as_built': 'As-Built Rigid Joint'}.get(key)
        else:
            name = None
        if name in registry:
            return name
        generic = getattr(self, 'ribbon_shortcuts', None) if include_generic else None
        return generic.binding_for(action) if generic is not None else None

    def open_ribbon_shortcut_settings(self, name):
        if name not in getattr(self, 'shortcut_registry', {}):
            return
        dialog = PreferencesDialog(self)
        dialog.focus_shortcut(name)
        dialog.exec()
        dialog.deleteLater()

    def open_preferences(self, section=None):
        dialog = PreferencesDialog(self, section if isinstance(section, str) else None)
        dialog.exec()
        printing = getattr(self, 'printing_workspace', None)
        if printing is not None and printing.isVisible():
            printing.refresh_environment()
            printing.ensure_running()
        dialog.deleteLater()

    def apply_shortcut_preferences(self, keys):
        from UI.main.file_save_shortcuts import FILE_SAVE_ACTIONS

        for name, key in keys.items():
            shortcut, _ = self.shortcut_registry[name]
            shortcut.setKey(QtGui.QKeySequence.fromString(key, QtGui.QKeySequence.PortableText))
            if name == 'Toggle Visibility':
                self.browser_visibility_shortcut.setKey(shortcut.key())
            action_key = {'Fillet': 'fillet_selected', 'Press Pull': 'press_pull', 'Appearance': 'appearance',
                          'Display Mesh Face Groups': 'mesh_display_groups', **FILE_SAVE_ACTIONS}.get(name)
            if action_key is not None and (action := self.command_actions.get(action_key)) is not None:
                action.setProperty('shortcutLabel', shortcut.key().toString(QtGui.QKeySequence.NativeText))
            if name == 'Move / Copy':
                for action in self.move_commands():
                    action.setProperty('shortcutLabel', shortcut.key().toString(QtGui.QKeySequence.NativeText))
            if name == 'Export':
                self.command_actions['export'].setShortcut(shortcut.key())
                self.command_actions['export'].setProperty(
                    'shortcutLabel', shortcut.key().toString(QtGui.QKeySequence.NativeText))
            if name == 'Compute All':
                self.command_actions['compute_all'].setProperty(
                    'shortcutLabel', shortcut.key().toString(QtGui.QKeySequence.NativeText))
            if name.startswith('Sketch: '):
                for action in self.sketch_actions.values():
                    if self.sketch_shortcut_name(action) == name:
                        action.setProperty('shortcutLabel', shortcut.key().toString(QtGui.QKeySequence.NativeText))
            self.settings.setValue(f'shortcuts/{name}', key)
        if (registry := getattr(self, 'ribbon_shortcuts', None)) is not None:
            registry.refresh_labels()

    def apply_preferences(self, settings, keys, *, persist=True):
        self.preferences = dict(settings)
        self.refresh_repeat_shortcut()
        self.apply_shortcut_preferences(keys)
        if persist:
            for key, value in settings.items():
                self.settings.setValue(f'preferences/{key}', value)
            self.settings.setValue('appearance/theme', settings['theme'])
        self.theme_mode = settings['theme']
        self.default_document_units = settings['units']
        manager = self.action_manager
        manager.set_grid_visible(settings['grid'])
        self.view_controls.apply_sketch_increment(self.view_controls.sketch_snap_mm)
        manager.auto_look_at_sketch = settings.get('auto_look_at_sketch', True)
        manager.auto_project_reference_edges = settings.get('auto_project_reference_edges', False)
        manager.auto_project_coplanar_geometry = settings.get('auto_project_coplanar_geometry', False)
        manager.snap_to_grid = settings['snap_grid']
        manager.snap_to_points = settings['snap_points']
        manager.selection_through = settings['select_through']
        manager.project_selection.color = '#ffe078' if settings['outline_style'] == 'High contrast' else '#63acff'
        manager.selection_color = manager.project_selection.color
        dimension_precision = settings['decimals'], settings.get('angular_decimals', 3)
        self.selection_summary.decimals = dimension_precision[0]
        precision_changed = getattr(manager, 'dimension_precision', None) != dimension_precision
        manager.dimension_precision = dimension_precision
        if precision_changed and manager.history_edit_id is not None:
            manager.render_history_sketch()
        navigation = self.mouse_navigation
        navigation.set_mouse_setup(settings.get('mouse_setup', 'Custom'))
        navigation.middle_orbits = settings['middle_orbits']
        navigation.invert_zoom = settings['invert_zoom']
        navigation.zoom_base = settings['zoom_speed'] / 100.
        navigation.constrain_orbit = settings['constrain_orbit']
        self.sync_orbit_presentation()
        navigation.touchpad_gestures = settings['touchpad']
        self.camera_transition.animations_enabled = settings['animate']
        self.navigation_cube.set_cube_size(settings['cube_size'], automatic=settings.get('cube_auto', False))
        self.view_controls.graphics.apply_preferences()
        if manager.current_part is None and manager.parametric_graph is None:
            self.view_controls.set_display(self.default_display_style())
        else:
            self.view_controls.refresh_display()
        self.recovery.directory = Path(settings['recovery_folder']) if settings['recovery_folder'] else self.default_recovery_directory
        self.recovery.limit = settings['recovery_limit']
        self.recovery.protected_paths = lambda: [doc.state.get('recovery', (None, None))[0]
                                                 for doc in self.documents.documents if doc.state is not None]
        self.recovery.configure_periodic(settings['recovery_interval'], settings.get('recovery_periodic', True))
        self.documents.start.refresh()
        font = self.window.font()
        font.setPointSizeF(self.default_font_size * settings['text_scale'] / 100.)
        self.window.setFont(font)
        self.add_style()
        self.shell_language.configure(settings['language'], settings['tooltips'])
        self.configure_ribbon_pins()
        self.update_ribbon_height()
        self.update_tool_state()

    def configure_ribbon_pins(self):
        settings = getattr(self, 'preferences', {})
        size = max(18, settings.get('icon_size', 32) - (6 if settings.get('compact') else 0))
        labels = settings.get('ribbon_labels', False)
        for group in self.tool_tabs.findChildren(RibbonGroup):
            group.configure_pins(labels, size)
        for tab in self.tool_tabs_widgets.values():
            if overflow := getattr(tab, 'ribbon_overflow', None):
                overflow.queue()

    def default_display_style(self):
        from UI.model.display_styles import style_key
        return style_key(self.preferences['display'])

    def report_status(self, message):
        self.update_tool_state()
        if isinstance(message, str) and (language := getattr(self, 'shell_language', None)):
            message = language.text(message)
        self.window.statusBar().showMessage(message)
        if (panel := getattr(self, 'sketch_modifier_panel', None)) is not None and not panel.property('ownsReviewStatus'):
            panel.set_message(message)

    def update_tool_state(self):
        manager = self.action_manager
        self.sync_design_intent_tabs()
        self.refresh_ribbon_shortcuts()
        if (mesh_commands := getattr(self, 'mesh_commands', None)) is not None:
            mesh_commands.refresh_availability()
        if manager.interaction_locked or manager.sketch_editing:
            if finish_navigation := getattr(getattr(self, 'mouse_navigation', None), 'finish_adaptive_navigation', None):
                finish_navigation()
        if (summary := getattr(self, 'selection_summary', None)) is not None:
            summary.refresh()
        if (palette := getattr(self, 'sketch_palette', None)) is not None:
            palette.refresh()
        if (set_mode := getattr(getattr(self, 'navigation', None), 'set_sketch_mode', None)) is not None:
            set_mode(manager.sketch_editing)
        self.sync_cube_navigation()
        sketch = getattr(self, 'tool_tabs_widgets', {}).get('sketch')
        if manager.sketch_editing and sketch is not None:
            index = self.tool_tabs.indexOf(sketch)
            if index >= 0 and not self.tool_tabs.isTabVisible(index):
                self.tool_tabs.setTabVisible(index, True)
                self.tool_tabs.setCurrentIndex(index)
        if (controls := getattr(self, 'view_controls', None)) is not None:
            controls.refresh_grid()
        if (sections := getattr(self, 'section_analysis', None)) is not None:
            sections.refresh()
        if (mass := getattr(self, 'mass_analysis', None)) is not None:
            mass.refresh()
        if (surface := getattr(self, 'surface_analysis', None)) is not None:
            surface.refresh()
        if (documents := getattr(self, 'documents', None)) is not None:
            documents.refresh()
        self.update_timeline_controls()
        if ((panel := getattr(self, 'sketch_modifier_panel', None)) is not None
                and panel.session is not manager.sketch_modifier):
            self.sketch_modifier_panel = None
            panel.session = None
            if isinstance(self.operation_panel, OperationPanel):
                self.operation_panel.return_buttons(panel)
            panel.hide()
            layout = self.operation_content.layout()
            layout.removeWidget(panel)
            if not layout.count():
                self.operation_panel.hide()
        session = self.ribbon_session()
        previous = getattr(self, 'active_ribbon_session', None)
        if session is not previous:
            if previous is not None and getattr(session, 'continuation_from', None) is previous:
                self.set_ribbon_action(getattr(self, 'active_ribbon_action', None), session)
            else:
                self.set_ribbon_action(None)
        for shortcut in getattr(self, 'sketch_shortcuts', ()):
            shortcut.setEnabled(manager.sketch_editing and not manager.interaction_locked)
        sketch_tool = manager.active_tool if manager.sketch_editing and not manager.interaction_locked else None
        if (precision := getattr(self, 'sketch_precision', None)) is not None:
            precision.set_tool(sketch_tool)
        if (polygon_sides := getattr(self, 'sketch_polygon_sides', None)) is not None:
            polygon_sides.set_tool(sketch_tool)
        action = getattr(self, 'active_ribbon_action', None)
        if (getattr(self, 'preferences', {}).get('command_hints', True) and action is not None
                and session is not None and session is manager.active_tool and session.is_drawing):
            if hint := drawing_hint(session, action.property('toolKey')):
                self.window.statusBar().showMessage(hint)

    def ribbon_session(self):
        manager = self.action_manager
        return (getattr(self, 'active_operation_dialog', None) or manager.sketch_modifier or manager.active_tool
                or getattr(manager, 'inline_spatial_session', None) or manager.profile_selection_callback or ('sketch plane' if manager.selecting_sketch_plane else None))

    def set_ribbon_action(self, action, session=None):
        previous = getattr(self, 'active_ribbon_action', None)
        self.active_ribbon_action, self.active_ribbon_session = action, session
        if previous is action:
            return
        for command, active in ((previous, False), (action, True)):
            if command is None:
                continue
            command.setCheckable(active)
            command.setChecked(active)
            highlight_ribbon_control(command.property('ribbonControl'), command if active else None)

    def design_command_notice(self, action):
        from UI.model.design_intent import HYBRID_DESIGN, command_design_notice

        graph = getattr(self.action_manager, 'parametric_graph', None)
        intent = graph.design_intent if isinstance(graph, FeatureGraph) else HYBRID_DESIGN
        notice = command_design_notice(intent,
                                       action.property('commandId'),
                                       action.property('designWorkspace'), action.property('designRibbonGroup'))
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda text: text)
        return translate(notice) if notice else None

    def run_ribbon_command(self, action, callback, sketch):
        if getattr(getattr(self, 'timeline_preview', None), 'editable', False):
            if not self.edit_at_history_marker():
                return
        if notice := self.design_command_notice(action):
            self.report_status(notice)
            return
        if (getattr(self.action_manager, 'active_component_occurrence', None) is not None
                and action.property('requiresRootContext')):
            self.report_status(self._component_context_notice())
            return
        from UI.main.sketch_to_model import finish_for_model_command
        if not sketch and not finish_for_model_command(self,action):
            return
        self.last_ribbon_action = action
        self.last_ribbon_sketch = sketch
        previous = self.ribbon_session()
        callback()
        session = self.ribbon_session()
        if session is not None and session is not previous:
            self.set_ribbon_action(action, session)
            if sketch and session is self.action_manager.active_tool:
                if action.property('toolKey') in PLANAR_ARC_COMMANDS:
                    # Reuse the command path without toggling its checked QAction.
                    session.continue_after_placement = lambda: self.repeat_planar_arc(action, callback)
                self.plotter.setFocus()
        elif action is getattr(self, 'active_ribbon_action', None):
            action.setChecked(session is not None)
        self.update_tool_state()

    def repeat_planar_arc(self, action, callback):
        manager = self.action_manager
        if manager.sketch_editing and not manager.interaction_locked and self.ribbon_session() is None:
            self.run_ribbon_command(action, callback, sketch=True)

    def confirm_sketch_input(self):
        if (editor := getattr(self, 'sketch_dimension_editor', None)) is not None and editor.commit():
            return
        if not self.sketch_precision.confirm():
            self.finish_sketch_interaction()

    def finish_sketch_interaction(self):
        manager = self.action_manager
        if (spatial := getattr(manager, 'inline_spatial_session', None)) is not None:
            spatial.finish()
            return
        modifier = manager.sketch_modifier
        if modifier is not None:
            panel = getattr(self, 'sketch_modifier_panel', None)
            if panel is not None and panel.confirm():
                return
            if (modifier.command == 'constraint' and modifier.has_complete_selection()
                    or modifier.command in ('project', 'intersect', 'include') and modifier.preselected):
                modifier.apply()
                return
        if self.stop_sketch_modifier() or manager.finish_profile_selection() or not manager.sketch_editing:
            return
        tool = manager.active_tool
        if tool is not None and getattr(tool, 'continue_after_placement', None) is not None:
            self.disable_active_tool(cancel_drawing=True)
        elif tool is not None and (tool.type in SPLINE_TOOLS
                                   or finishable_drawing(tool) and hasattr(tool, 'finish_drawing')):
            tool.finish_drawing()
        elif finishable_drawing(tool):
            self.disable_active_tool()
            manager.status_callback('Line finished.')
        self.update_tool_state()

    def cancel_selection(self, *, skip_marking=False):
        if (queue := getattr(self, 'component_capture', None)) is not None and queue.cancel():
            return
        if (editor := getattr(self, 'sketch_dimension_editor', None)) is not None and editor.cancel():
            return
        marking = getattr(self, 'marking_gesture', None)
        if not skip_marking and marking is not None and marking.cancel():
            return
        inputs = getattr(self, 'panel_inputs', None)
        if (prompt := getattr(inputs, 'active_dialog', None)) is not None:
            if prompt.property('cancelPickBeforeClose') and prompt.cancel_geometry_pick():
                return
            prompt.reject()
            return
        printing = getattr(self, 'printing_workspace', None)
        if printing is not None and not printing.isHidden():
            self.leave_printing_workspace()
            return
        tabs = getattr(self, 'tool_tabs', None)
        ribbon = tabs.currentWidget() if tabs is not None else None
        if ribbon is not None and any(group.cancel_reorder() for group in ribbon.findChildren(RibbonGroup)):
            return
        if (gesture := getattr(self, 'sketch_trim_gesture', None)) is not None and gesture.cancel():
            return
        if (gesture := getattr(self, 'sketch_line_gesture', None)) is not None and gesture.cancel():
            return
        if getattr(self, 'scene_selection', None) is not None and self.scene_selection.cancel():
            return
        if self.timeline_preview is not None:
            if self.cancel_sketch_face_pick():
                self.show_history_row(self.timeline_widget.marker_row)
            else:
                self.history_preview_action.setChecked(False)
            return
        navigation = getattr(self, 'mouse_navigation', None)
        if navigation is not None and navigation.cancel_pivot_click():
            return
        if getattr(navigation, 'mode', None) is not None:
            self.set_navigation_mode(None)
            return
        if (dialog := getattr(self, 'active_operation_dialog', None)) is not None:
            if hasattr(dialog, 'cancel_geometry_pick') and dialog.cancel_geometry_pick():
                return
            dialog.reject()
            return
        if self.stop_sketch_modifier():
            return
        manager = self.action_manager
        if (spatial := getattr(manager, 'inline_spatial_session', None)) is not None:
            if getattr(spatial, 'cancel_orientation_pick', lambda: False)() is True:
                return
            spatial.stop()
            self.report_status('3D sketch tool stopped.')
            return
        if manager.sketch_editing and manager.active_tool is not None:
            self.disable_active_tool(cancel_drawing=True)
            manager.status_callback('Sketch tool stopped.')
            return
        was_selecting_plane = manager.selecting_sketch_plane
        cancelled = manager.cancel_pending_selection()
        if cancelled and was_selecting_plane:
            self.leave_sketch_workspace()
        elif not cancelled and manager.sketch_editing:
            draft, saved = manager.history_edit_graph, manager.parametric_graph
            insertion = getattr(self, '_insert_sketch_return', None)
            saved_draft = insertion[2] if insertion is not None else saved.to_data() if saved is not None else None
            changed = bool((manager.get_current_sketch_data() or {}).get('sketch_func')) or (
                draft is not None and draft.to_data() != saved_draft)
            if changed and QtWidgets.QMessageBox.question(self.window, 'Discard sketch edits',
                    'Discard the edits made to this sketch?', QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                    QtWidgets.QMessageBox.No) != QtWidgets.QMessageBox.Yes:
                return
            if manager.cancel_history_sketch():
                self.leave_sketch_workspace()
        elif not cancelled and leave_marker_edit(manager):
            manager.status_callback('Returned to the current model.')
        elif not cancelled and (controls := getattr(self, 'view_controls', None)) is not None:
            controls.full_screen.exit()

    def set_standard_view(self, name):
        if self.action_manager.sketch_editing:
            self.action_manager.status_callback("Finish the sketch before changing the viewing direction.")
            return
        orientation = getattr(self.action_manager, 'modeling_orientation', DEFAULT_MODELING_ORIENTATION)
        front = getattr(self.action_manager, 'cube_front', 0)
        if name == 'isometric':
            view_isometric(self.plotter, orientation, front=front)
        else:
            vector, up = standard_axes(name, orientation, front)
            self.plotter.view_vector(vector, viewup=up)

    def set_document_orientation(self, orientation):
        # Conventions affect only how cameras are interpreted or initialized.
        orientation = validate_modeling_orientation(orientation)
        self.action_manager.modeling_orientation = orientation
        if (cube := getattr(self, 'navigation_cube', None)) is not None:
            cube.set_modeling_orientation(orientation)
        controls = getattr(self, 'view_controls', None)
        if (scene := getattr(controls, 'viewport_scene', None)) is not None:
            scene.modeling_orientation = orientation

    def set_document_cube_front(self, front):
        front = validate_cube_front(front)
        self.action_manager.cube_front = front
        if (cube := getattr(self, 'navigation_cube', None)) is not None:
            cube.set_cube_front(front)
        controls = getattr(self, 'view_controls', None)
        if (scene := getattr(controls, 'viewport_scene', None)) is not None:
            scene.cube_front = front
        if (projection := getattr(controls, 'hybrid_projection', None)) is not None:
            projection.queue()

    def _look_at_allowed(self):
        manager = self.action_manager
        if (manager.sketch_editing or manager.selecting_sketch_plane or manager.pending_sketch
                or manager.interaction_locked or manager.profile_selection_callback is not None):
            manager.status_callback('Finish the active operation before using Look At.')
            return False
        return True

    def _apply_look_at(self, target):
        camera = self.plotter.camera
        try:
            normal, up = target.camera_axes()
        except ValueError as exc:
            self.action_manager.status_callback(str(exc))
            return False
        distance = np.linalg.norm(np.asarray(camera.GetPosition()) - np.asarray(camera.GetFocalPoint()))
        if distance < 1e-9:
            distance = 100.0
        # Avoid letting a residual ViewCube animation overwrite the chosen view.
        if (transition := getattr(self, 'camera_transition', None)) is not None:
            transition.stop()
        camera.SetFocalPoint(*target.center)
        camera.SetPosition(*(np.asarray(target.center) + normal * distance))
        camera.SetViewUp(*up)
        self.plotter.enable_parallel_projection()
        if (controller := getattr(self, 'view_controls', None)) is not None:
            controller.refresh_display()
        else:
            self.plotter.render()
        return True

    def look_at_selection(self):
        if not self._look_at_allowed():
            return False
        manager = self.action_manager
        camera = self.plotter.camera
        target = manager.look_at_selection_target(np.subtract(camera.GetPosition(), camera.GetFocalPoint()))
        if target is None:
            manager.status_callback('Select a planar face, construction plane, profile, or straight edge first.')
            return False
        return self._apply_look_at(target)

    def toggle_look_at(self, checked):
        if not checked:
            self.set_navigation_mode(None)
            return
        if not self._look_at_allowed():
            self.sync_navigation_mode(None)
            return
        camera = self.plotter.camera
        target = self.action_manager.look_at_selection_target(np.subtract(camera.GetPosition(), camera.GetFocalPoint()))
        if target is not None:
            self.set_navigation_mode(None)
            self._apply_look_at(target)
            return
        self.mouse_navigation.look_at_click = self.look_at_canvas
        self.set_navigation_mode('look_at')
        self.plotter.setFocus()
        self.report_status('Click a planar face, construction plane, profile, or straight edge. Press Escape to cancel.')

    def look_at_canvas(self, pixel):
        if not self._look_at_allowed():
            return False
        target = self.action_manager.look_at_target_at_pixel(pixel)
        if target is None:
            self.report_status('Choose a visible planar object. Press Escape to cancel.')
            return False
        return self._apply_look_at(target)

    @staticmethod
    def operation_parameters(dialog):
        if isinstance(dialog, SplitFaceDialog):
            if dialog.groups:
                return {'Selected faces': sum(len(group['faces']) for group in dialog.groups),
                        'Splitting tools': sum(len(group['tools']) for group in dialog.groups)}
            return {'Selected faces': len(dialog.face_indices), 'Splitting tools': len(dialog.selected_tools)}
        parameters = {}
        for form in dialog.findChildren(QtWidgets.QFormLayout):
            for row in range(form.rowCount()):
                if not form.isRowVisible(row):
                    continue
                label_item = form.itemAt(row, QtWidgets.QFormLayout.LabelRole)
                field_item = form.itemAt(row, QtWidgets.QFormLayout.FieldRole)
                if field_item is None:
                    field_item = form.itemAt(row, QtWidgets.QFormLayout.SpanningRole)
                if field_item is None or field_item.widget() is None:
                    continue
                field = field_item.widget()
                label = label_item.widget().text().rstrip(':') if label_item and label_item.widget() else ''
                if isinstance(field, QtWidgets.QCheckBox):
                    label, value = label or field.text(), field.isChecked()
                elif isinstance(field, (QtWidgets.QDoubleSpinBox, QtWidgets.QSpinBox)):
                    value = field.value()
                elif isinstance(field, QtWidgets.QComboBox):
                    value = field.currentText()
                else:
                    continue
                if label:
                    parameters[label] = value
        if hasattr(dialog, 'indices'):
            parameters['Profile indices'] = ', '.join(str(index + 1) for index in dialog.indices)
        elif hasattr(dialog, 'index'):
            parameters['Profile index'] = dialog.index + 1
        if getattr(dialog, 'axis_label', None):
            parameters['Axis geometry'] = dialog.axis_label
        if getattr(dialog, 'target_label', None) and dialog.extent.currentData() == 'to_object':
            parameters['Target geometry'] = dialog.target_label
        if (isinstance(dialog, TransformDialog) and dialog.kind == 'move'
                and dialog.scope.currentData() == 'selected' and len(indices := dialog.move_target_indices()) > 1):
            parameters['Selected body indices'] = ', '.join(str(index + 1) for index in indices)
        elif getattr(dialog, 'selected_body', None) is not None and getattr(dialog, 'scope', None) is not None and dialog.scope.currentData() == 'selected':
            parameters['Selected body index'] = dialog.selected_body + 1
        if getattr(dialog, 'face_index', -1) >= 0:
            parameters['Selected face index'] = dialog.face_index + 1
        if hasattr(dialog, 'edge_indices') and dialog.edge_indices:
            parameters['Selected edges'] = ', '.join(str(i + 1) for i in dialog.edge_indices)
        return parameters

    def refresh_timeline_geometry(self):
        manager = self.action_manager
        if (getattr(self, 'timeline_preview', None) is not None
                or getattr(self, '_timeline_scope_graph', None) is not manager.parametric_graph
                or not hasattr(self, 'timeline_widget')):
            manager.show_timeline_geometry()
            return
        identities = (item.data(QtCore.Qt.UserRole) for item in self.timeline_widget.selectedItems()
                      if not item.isHidden())
        manager.show_timeline_geometry(identity for identity in identities if isinstance(identity, str))

    def refresh_timeline(self):
        if self.action_manager.current_part is not None:
            from UI.main.heal_process import prewarm
            prewarm(self)
        self.sync_design_intent_tabs()
        self.sync_document_modeling_mode()
        if (mesh_commands := getattr(self, 'mesh_commands', None)) is not None:
            mesh_commands.refresh_availability()
        if getattr(self, 'timeline_preview', None) is not None:
            self.history_preview_action.setChecked(False)
        timeline = self.action_manager.timeline
        self.action_manager.object_visibility.refresh()
        graph = self.action_manager.parametric_graph
        if hasattr(self, 'model_browser'):
            self.model_browser.refresh(self.action_manager)
        self.sync_surface_bodies()
        self.sync_mesh_component_frames()
        if (canvases := getattr(self, 'canvas_images', None)) is not None:
            canvases.refresh()
        if hasattr(self, 'view_controls'):
            self.view_controls.refresh_display()
        if hasattr(self, 'documents'):
            self.documents.refresh()
        self.timeline_widget.blockSignals(True)
        self.timeline_widget.clear()
        start = QtWidgets.QListWidgetItem('Start')
        start.setData(START_ROLE, True)
        start.setToolTip('Start of history')
        self.timeline_widget.addItem(start)
        marker = getattr(self.action_manager, 'marker_edit', None)
        if marker is not None:
            # The viewport and Browser use the editable prefix. The timeline
            # still needs the original downstream operations and their IDs.
            graph = marker.graph
        self._timeline_revealed = None
        self._timeline_scope_graph = graph
        self._timeline_component_index = None
        self._timeline_features = entries = graph.features if graph is not None else ()
        self._timeline_component_names = None
        if graph is not None:
            icons = {PARAMETER_PIN_KIND: 'derive_solid', DERIVE_SKETCH_KIND: 'derive_sketch', 'planar_sketch': 'sketch', 'rectangle_sketch': 'sketch', 'datum_plane': 'plane',
                     'local_component_from_external': 'new_component', 'external_component_reference': 'external_component', 'local_component_instance': 'new_component', 'delete_body': 'delete_body', 'remove_objects': 'delete_body', 'remove_selected_root_body': 'delete_body', 'remove_construction_plane': 'plane',
                     'frozen_body': 'direct_model', 'base_feature': 'direct_model',
                     'material_body_identity': 'physical_material', 'fillet': 'fillet_all', 'chamfer': 'chamfer_all'}
            failed_graph, failed_id, failure = getattr(self, 'compute_failure', (None, None, ''))
            if failed_graph is not graph:
                self.compute_failure = (None, None, '')
                failed_id = None
            replay_errors = getattr(graph, 'replay_errors', {})
            for index, feature in enumerate(entries):
                key = (feature.parameters.get('type', 'box') if feature.kind == 'primitive'
                       else icons.get(feature.kind, feature.kind))
                item = QtWidgets.QListWidgetItem(tool_icon(key), feature.name)
                item.setData(QtCore.Qt.UserRole, feature.id)
                item.setData(QtCore.Qt.UserRole + 1, feature.name)
                if feature.id == failed_id or feature.id in replay_errors:
                    item.setData(ERROR_ROLE, True)
                    reason = failure if feature.id == failed_id else replay_errors[feature.id]
                    item.setToolTip(f'{feature.name}\n{reason}')
                elif feature.id in graph.blocked:
                    item.setForeground(self.timeline_widget.palette().color(QtGui.QPalette.PlaceholderText))
                    item.setData(INACTIVE_ROLE, True)
                    if not feature.suppressed:
                        item.setData(WARNING_ROLE, True)
                    item.setToolTip(f'{feature.name}\n{graph.blocked[feature.id]}')
                elif issues := graph.link_issues.get(feature.id):
                    item.setData(WARNING_ROLE, True)
                    item.setToolTip(f'{feature.name}\n' + '\n'.join(issues.values()))
                else:
                    hint = {'loft': 'Double-click to edit Loft', 'split_face': 'Double-click to edit Split Face',
                            'thread': 'Double-click to edit Thread'}.get(feature.kind, 'Right-click for feature actions')
                    item.setToolTip(f'{index + 1}. {feature.name}\n{hint}')
                self.timeline_widget.addItem(item)
            self.apply_timeline_groups()
            # The history marker is a playback position, not a selection. Selecting
            # the last feature here paints an unlit overlay on newly built faces.
            self.timeline_widget.setCurrentRow(marker.step if marker else len(entries),
                                               QtCore.QItemSelectionModel.NoUpdate)
            self.timeline_widget.blockSignals(False)
            self.update_timeline_controls()
            return
        for option in (getattr(self, 'timeline_filter_action', None), getattr(self, 'timeline_swatches_action', None)):
            if option is not None:
                option.setEnabled(False)
        for index, entry in enumerate(timeline.entries):
            title = entry['title']
            key = title.casefold().split(maxsplit=1)[0] if title.strip() else 'feature'
            item = QtWidgets.QListWidgetItem(tool_icon(key), title)
            if index >= timeline.cursor:
                item.setForeground(self.timeline_widget.palette().color(QtGui.QPalette.PlaceholderText))
            item.setToolTip(f'{index + 1}. {title}\nDouble-click to inspect parameters')
            self.timeline_widget.addItem(item)
        self.timeline_widget.setCurrentRow(timeline.cursor, QtCore.QItemSelectionModel.NoUpdate)
        self.timeline_widget.blockSignals(False)
        self.update_timeline_controls()

    def navigate_timeline(self, row):
        if row < 0:
            return
        if getattr(self, 'timeline_preview', None) is not None:
            self.show_history_row(row)
            if row == self.timeline_widget.count() - 1:
                self.pause_history_playback()
            self.update_timeline_controls()
            return
        manager = self.action_manager
        if manager.interaction_locked:
            if not (manager.parametric_graph is not None
                    and type(getattr(self, 'active_operation_dialog', None)) is ExtrudeDialog):
                self.refresh_timeline()
            return
        if manager.parametric_graph is not None:
            self.update_timeline_controls()
            return
        while manager.timeline.cursor > row:
            if not manager.undo_solid():
                break
        while manager.timeline.cursor < row:
            if not manager.redo_solid():
                break
        self.refresh_timeline()

    def can_move_history_marker(self):
        from UI.model.direct_document_mode import direct_document_root
        manager = self.action_manager
        return (manager.parametric_graph is not None and direct_document_root(manager.parametric_graph) is None
                and not getattr(self, '_history_move_open', False)
                and (self.timeline_preview is not None or not manager.interaction_locked)
                and not (manager.sketch_editing or manager.pending_sketch or manager.selecting_sketch_plane
                         or manager.profile_selection_callback is not None))

    def move_history_marker(self, row):
        last = self.timeline_widget.count() - 1
        if not (0 <= row <= last and self.can_move_history_marker()):
            return
        leave_marker_edit(self.action_manager)
        if row == last:
            if self.timeline_preview is not None:
                self.history_preview_action.setChecked(False)
            else:
                self.timeline_widget.setCurrentRow(last)
                self.update_timeline_controls()
            return
        if self.timeline_preview is None:
            self.timeline_widget.setCurrentRow(row)
            self.history_preview_action.setChecked(True)
        else:
            self.timeline_widget.setCurrentRow(row)
        enable_marker_input(self)
        if (item := self.timeline_widget.marker_item(row)) is not None:
            self.timeline_widget.scrollToItem(item)

    def edit_at_history_marker(self, *, step=None):
        manager = self.action_manager
        if self.timeline_preview is None or not self.can_move_history_marker():
            return False
        row = self.timeline_widget.marker_row
        step = row if step is None else step
        self.history_preview_action.setChecked(False)
        if step == len(manager.parametric_graph.features):
            return True
        try:
            begin_marker_edit(manager, step, resume_step=row)
        except (ValueError, RuntimeError) as exc:
            self.move_history_marker(row)
            manager.status_callback(str(exc))
            return False
        manager.status_callback('Editing at the history marker. Later operations will be rebuilt.')
        return True

    def toggle_history_preview(self, checked):
        from UI.model.direct_document_mode import direct_document_root
        manager = self.action_manager
        button = self.history_preview_action
        if checked:
            if leave_marker_edit(manager):
                with QtCore.QSignalBlocker(button):
                    button.setChecked(False)
                self.update_timeline_controls()
                return
            if (manager.interaction_locked or manager.parametric_graph is None
                    or direct_document_root(manager.parametric_graph) is not None or manager.sketch_editing
                    or manager.pending_sketch or manager.selecting_sketch_plane
                    or manager.profile_selection_callback is not None):
                with QtCore.QSignalBlocker(button):
                    button.setChecked(False)
                manager.status_callback('Finish the current operation before previewing history.')
                return
            manager.clear_timeline_geometry()
            self.timeline_preview = TimelinePreview(manager, surfaces=getattr(self, 'surface_body_scene', None),
                meshes=getattr(self, 'mesh_scene', None),
                hidden_mesh_owners=lambda: getattr(self.model_browser, 'hidden_components', ()))
        else:
            preview = self.timeline_preview
            if preview is None:
                return
            self.pause_history_playback()
            self.history_resume_after_scrub = False
            with QtCore.QSignalBlocker(self.history_slider):
                self.history_slider.setSliderDown(False)
            self.cancel_sketch_face_pick()
            if hasattr(self, '_marker_input'):
                self.plotter.removeEventFilter(self._marker_input)
            self.timeline_preview = None
            preview.close()
            last = self.timeline_widget.count() - 1
            with QtCore.QSignalBlocker(self.timeline_widget):
                self.timeline_widget.setCurrentRow(last)
            if (item := self.timeline_widget.marker_item(last)) is not None:
                self.timeline_widget.scrollToItem(item)
            manager.status_callback('Returned to the current model.')
        manager.interaction_locked = checked
        if suspend := getattr(getattr(self, 'model_browser', None), 'set_component_origins_suspended', None):
            suspend(checked)
        if (sections := getattr(self, 'section_analysis', None)) is not None:
            sections.refresh()
        if (mass := getattr(self, 'mass_analysis', None)) is not None:
            mass.refresh()
        if (surface := getattr(self, 'surface_analysis', None)) is not None:
            surface.refresh()
        for widget in (self.tool_tabs, self.model_commands, self.model_browser):
            widget.setEnabled(not checked)
        for shortcut in self.shortcuts:
            if shortcut is not self.escape_shortcut:
                shortcut.setEnabled(not checked)
        self.refresh_ribbon_shortcuts(force=True)
        button.setText('Return to model' if checked else 'Preview history')
        if checked:
            self.show_history_row(max(0, self.timeline_widget.currentRow()))
        self.update_timeline_controls()

    def show_history_row(self, row):
        self.cancel_sketch_face_pick()
        try:
            self.timeline_preview.show(row)
        except (ValueError, RuntimeError) as exc:
            self.history_preview_action.setChecked(False)
            self.action_manager.status_callback(f'Could not preview this timeline step. {exc}')
            return
        title = self.timeline_widget.item(row).text()
        detail = ' · No solid body' if self.timeline_preview.solid_id is None else ''
        self.action_manager.status_callback(f'History preview · {title}{detail}')

    def timeline_context_menu(self, position):
        item = self.timeline_widget.itemAt(position)
        if item is None or self.timeline_widget.row(item) <= 0:
            return
        index = self.timeline_widget.row(item) - 1
        if self.timeline_preview is not None:
            if item.data(GROUP_ROLE) == 'collapsed':
                self.collapsed_timeline_group_menu(index + 1, position)
                return
            self.history_preview_context_menu(item, position)
            return
        if self.action_manager.interaction_locked:
            return
        marker = getattr(self.action_manager, 'marker_edit', None)
        if marker is not None and index >= marker.step:
            self.move_history_marker(index + 1)
            return
        if self.action_manager.parametric_graph is not None:
            self.parametric_context_menu(index, position)
            return
        menu = QtWidgets.QMenu(self.timeline_widget)
        rename_action = menu.addAction('Rename operation')
        chosen = menu.exec(self.timeline_widget.mapToGlobal(position))
        if chosen != rename_action:
            return
        old_title = self.action_manager.timeline.entries[index]['title']
        title, accepted = self.panel_inputs.getText(self.window, 'Rename operation', 'Name:', text=old_title)
        if accepted:
            try:
                self.action_manager.timeline.rename(index, title)
                self.refresh_timeline()
            except ValueError as exc:
                QtWidgets.QMessageBox.warning(self.window, 'Rename operation', str(exc))

    def timeline_feature_editor(self, feature, graph, *, from_preview=False):
        from UI.model.form_box_solid_output import FORM_BOX_SOLID_KIND

        if feature.kind == FORM_BOX_SOLID_KIND:
            return (None if from_preview or self.action_manager.parametric_graph is not graph
                    or not self.can_edit_feature(feature) else lambda: self.open_finished_form_source(feature.id))
        editor = {'form_plane': self.open_form_plane, 'form_box': self.open_form_box,
                  'form_bridge': self.open_form_bridge, 'bezier_surface': self.open_bezier_surface,
                  'patch_rectangular_bezier_rail': self.open_rail_patch}.get(feature.kind)
        if editor is not None:
            return None if from_preview else lambda: editor(edit_id=feature.id)
        if feature.id not in graph.results:
            return None
        if feature.kind == 'fillet' and {'full_round', 'full_round_sets'}.intersection(feature.parameters):
            return lambda: self.edit_feature_settings(feature)
        if (feature.kind in ('construction_mirror', 'material_mirror')
                or feature.parameters.get('method') == 'construction_mirror_instance'):
            saved = graph.feature_step(feature.input_id) if feature.kind.startswith('datum_') else feature
            return None if from_preview or saved is None else lambda: self.open_entity_mirror(editing=saved)
        if feature.kind == 'construction_pattern' or feature.parameters.get('method') == 'construction_pattern_instance':
            saved = graph.feature_step(feature.input_id) if feature.kind != 'construction_pattern' else feature
            return None if from_preview or saved is None else lambda: self.open_construction_pattern(editing=saved)
        if feature.kind == 'placed_primitive':
            return None if from_preview else lambda: self.open_placed_primitive(editing=feature)
        if feature.kind == 'emboss' and 'native_emboss' in feature.parameters:
            return None if from_preview else lambda: self.open_native_emboss(editing=feature)
        if feature.kind == 'face_pattern':
            return None if from_preview else lambda: self.open_face_pattern(editing=feature)
        if feature.kind == 'split_body' and 'split_supports' in feature.parameters:
            return None if from_preview else lambda: self.open_split_body_mixed(editing=feature)
        if feature.kind == 'split_body' and 'split_planes' in feature.parameters:
            return None if from_preview else lambda: self.open_split_body_by_planes(editing=feature)
        if feature.kind in ('replace_face', 'delete_face_heal', 'move_planar_faces'):
            return None if from_preview else lambda: self.open_face_edit(feature.kind, editing=feature)
        if feature.kind == 'boundary_fill':
            return None if from_preview else lambda: self.open_boundary_fill(editing=feature)
        if feature.kind in ('rib', 'web') and 'reinforcement' in feature.parameters:
            return None if from_preview else lambda: self.open_reinforcement(feature.kind, editing=feature)
        if feature.kind == TOLERANT_OPEN_SHELL_KIND:
            return None if from_preview else lambda: self.open_tolerant_stitch(edit_id=feature.id)
        if feature.kind == CLOSED_STITCH_KIND:
            return None if from_preview else lambda: self.open_closed_stitch(edit_id=feature.id)
        if feature.kind == TWO_POINT_PATCH_KIND:
            return None if from_preview else lambda: self.open_two_point_patch(edit_id=feature.id)
        if feature.kind == POINT_PATCH_KIND:
            return None if from_preview else lambda: self.open_point_patch(edit_id=feature.id)
        if feature.kind == OPEN_SHELL_STITCH_KIND:
            return None if from_preview else lambda: self.open_shell_stitch(edit_id=feature.id)
        if feature.kind == PLANAR_STITCH_KIND:
            return None if from_preview else lambda: self.open_planar_stitch(edit_id=feature.id)
        if feature.kind == EXTEND_OPPOSITE_SURFACE_KIND:
            return None if from_preview else lambda: self.open_extend_opposite(edit_id=feature.id)
        if feature.kind in (POLYGON_SPLINE_SIDE_KIND,BEZIER_POLYGON_CONTINUE_KIND):
            return None if from_preview else lambda: self.open_polygonal_spline_range(edit_id=feature.id)
        if feature.kind == TRIM_EXTRUSION_ROUND_SLOT_KIND:
            return None if from_preview else lambda: self.open_extrusion_round_slot(edit_id=feature.id)
        if feature.kind in (EXTEND_PARAMETRIC_SURFACE_KIND, TRIM_PARAMETRIC_SURFACE_KIND):
            return None if from_preview else lambda: self.open_parametric_surface_range(edit_id=feature.id)
        if feature.kind in (CYLINDER_EXTEND_KIND, CONE_EXTEND_KIND, SPHERE_EXTEND_KIND):
            return None if from_preview else lambda: self.open_extend_cylinder(edit_id=feature.id)
        if feature.kind == 'tangent_slider_relationship':
            return None if from_preview else lambda: self.open_tangent_relationship(edit_id=feature.id)
        if feature.kind == 'local_component_mirror':
            return None if from_preview else lambda: self.open_mirror_component(edit_id=feature.id)
        if feature.kind in (EXTEND_SURFACE_KIND, EXTEND_HINGED_SURFACE_KIND):
            return None if from_preview else lambda: self.open_extend_surface(edit_id=feature.id)
        if feature.kind in (SPLIT_PROJECTED_SPLINE_KIND, SPLIT_PROJECTED_SPLINE_INNER):
            return None if from_preview else lambda: self.open_projected_spline_split(edit_id=feature.id)
        if feature.kind == SOLID_TRIM_SURFACE_KIND:
            return None if from_preview else lambda: self.open_solid_surface_trim(edit_id=feature.id)
        if feature.kind in (TRIM_SURFACE_KIND, TRIM_POLYNOMIAL_POLYGON_KIND, CONIC_SPLINE_TRIM_KIND, CONCAVE_SPLINE_TRIM_KIND):
            return None if from_preview else lambda: self.open_trim_surface(edit_id=feature.id)
        if feature.kind == 'surface_body_mirror':
            from UI.main.surface_body_mirror_dialog import open_surface_body_mirror
            return None if from_preview else lambda: open_surface_body_mirror(self, edit_id=feature.id)
        if feature.kind == BOUNDARY_PATCH_KIND:
            return None if from_preview else lambda: self.open_boundary_patch(edit_id=feature.id)
        if feature.kind == 'ruled_surface_loft':
            return None if from_preview else lambda: self.open_ruled_surface_loft(edit_id=feature.id)
        if feature.kind == LOFT_SURFACE_KIND:
            return None if from_preview else lambda: self.open_loft_surface(edit_id=feature.id)
        if feature.kind == 'linear_solid_sweep':
            return None if from_preview else lambda: self.open_linear_solid_sweep(editing=feature)
        if feature.kind == SWEEP_ARC_SURFACE_KIND:
            return None if from_preview else lambda: self.open_arc_sweep_surface(edit_id=feature.id)
        if feature.kind == SWEEP_SURFACE_KIND:
            return None if from_preview else lambda: self.open_sweep_surface(edit_id=feature.id)
        if feature.kind == REVOLVE_SURFACE_KIND:
            return None if from_preview else lambda: self.open_revolve_surface(edit_id=feature.id)
        if feature.kind == EXTRUDE_SURFACE_KIND:
            return None if from_preview else lambda: self.open_extrude_surface(edit_id=feature.id)
        if feature.kind == 'offset_axial_surface_shell':
            from UI.main.axial_surface_range import open_axial_surface_offset

            return None if from_preview else lambda: open_axial_surface_offset(self, edit_id=feature.id)
        if feature.kind == 'extend_axial_surface_shell':
            from UI.main.axial_surface_range import open_axial_surface_range

            return None if from_preview else lambda: open_axial_surface_range(self, edit_id=feature.id)
        if feature.kind == 'thicken_axial_surface_shell':
            from UI.main.axial_surface_wall import open_axial_surface_wall

            return None if from_preview else lambda: open_axial_surface_wall(self, edit_id=feature.id)
        if feature.kind == SPHERE_OFFSET_KIND:
            return None if from_preview else lambda: self.open_spherical_offset(edit_id=feature.id)
        if feature.kind == TORUS_OFFSET_KIND:
            return None if from_preview else lambda: self.open_toroidal_offset(edit_id=feature.id)
        if feature.kind == TORUS_SECTOR_KIND:
            return None if from_preview else lambda: self.open_toroidal_sector(edit_id=feature.id)
        if feature.kind == TORUS_EXTEND_KIND:
            return None if from_preview else lambda: self.open_toroidal_extension(edit_id=feature.id)
        if feature.kind == CONE_OFFSET_KIND:
            return None if from_preview else lambda: self.open_conical_offset(edit_id=feature.id)
        if feature.kind == CYLINDER_OFFSET_KIND:
            return None if from_preview else lambda: self.open_cylindrical_offset(edit_id=feature.id)
        if feature.kind in (SURFACE_KIND, 'offset_freeform_surface', POLYGON_SPLINE_OFFSET_KIND):
            return None if from_preview else lambda: self.open_offset_surface(edit_id=feature.id)
        if feature.kind in (THICKEN_KIND, ROUND_THICKEN_KIND, TORUS_THICKEN_KIND, 'thicken_freeform_surface', 'thicken_polygonal_native_spline', *CYLINDRICAL_THICKEN_KINDS):
            return None if from_preview else lambda: self.open_thicken_surface(edit_id=feature.id)
        if feature.kind == 'ball_joint_center':
            from UI.main.rigid_joint_dialog import edit_ball_joint
            return None if from_preview else lambda: edit_ball_joint(self, feature.id)
        if feature.kind == 'planar_joint_face':
            from UI.main.rigid_joint_dialog import edit_planar_joint
            return None if from_preview else lambda: edit_planar_joint(self, feature.id)
        if feature.kind == 'pin_slot_joint_orthogonal':
            from UI.main.rigid_joint_dialog import edit_pin_slot_joint
            return None if from_preview else lambda: edit_pin_slot_joint(self, feature.id)
        if feature.kind == 'cylindrical_joint_axis':
            from UI.main.rigid_joint_dialog import edit_cylindrical_joint
            return None if from_preview else lambda: edit_cylindrical_joint(self, feature.id)
        if feature.kind == 'slider_joint_axis':
            from UI.main.rigid_joint_dialog import edit_slider_joint
            return None if from_preview else lambda: edit_slider_joint(self, feature.id)
        if feature.kind == 'revolute_joint_circle':
            from UI.main.rigid_joint_dialog import edit_revolute_joint
            return None if from_preview else lambda: edit_revolute_joint(self, feature.id)
        if feature.kind == 'rigid_joint_aligned':
            from UI.main.rigid_joint_dialog import edit_rigid_joint
            return None if from_preview else lambda: edit_rigid_joint(self, feature.id)
        if feature.kind == 'assembly_pose_preset':
            return None if from_preview else lambda: self.open_position_presets(feature.id)
        if feature.kind == 'plastic_screw_boss':
            from UI.main.plastic_screw_boss_dialog import open_screw_boss
            return None if from_preview else lambda: open_screw_boss(self, editing=feature)
        if feature.kind in ('sheet_unfold', 'sheet_unfold_hole'):
            return None if from_preview else lambda: self.edit_sheet_development(feature)
        if feature.kind == 'drawing_annotations':
            from UI.main.drawing_annotation_editor import open_drawing_annotations

            return None if from_preview else lambda: open_drawing_annotations(self, edit_id=feature.id)
        if feature.kind == 'drawing_base_view':
            from UI.main.drawing_from_design import edit_base_drawing_view

            return None if from_preview else lambda: edit_base_drawing_view(self, feature.id)
        if feature.kind == 'drawing_projected_view':
            from UI.main.drawing_from_design import add_projected_drawing_view

            return None if from_preview else lambda: add_projected_drawing_view(self, edit_id=feature.id)
        if feature.kind in ('drawing_section_view', 'drawing_detail_view'):
            from UI.main.drawing_child_dialog import open_drawing_child

            return None if from_preview else lambda: open_drawing_child(
                self, section=feature.kind == 'drawing_section_view', edit_id=feature.id)
        if feature.kind == 'sheet_flat_pattern':
            from UI.main.sheet_flat_pattern_dialog import open_flat_pattern
            return None if from_preview else lambda: open_flat_pattern(self, edit_id=feature.id)
        if feature.kind == 'sheet_edge_flange':
            from UI.main.sheet_edge_flange_dialog import open_sheet_edge_flange
            return None if from_preview else lambda: open_sheet_edge_flange(self, edit_id=feature.id)
        if feature.kind == 'sheet_corner_relief':
            from UI.main.sheet_corner_relief_dialog import open_sheet_corner_relief
            return None if from_preview else lambda: open_sheet_corner_relief(self, edit_id=feature.id)
        if feature.kind == 'sheet_line_bend':
            from UI.main.sheet_line_bend_dialog import open_sheet_line_bend
            return None if from_preview else lambda: open_sheet_line_bend(self, edit_id=feature.id)
        if feature.kind == 'sheet_parallel_bends':
            from UI.main.sheet_parallel_bend_dialog import open_parallel_bend
            return None if from_preview else lambda: open_parallel_bend(self, edit_id=feature.id)
        if feature.kind == 'sheet_opposite_returns':
            from UI.main.sheet_opposite_returns_dialog import open_opposite_returns
            return None if from_preview else lambda: open_opposite_returns(self, edit_id=feature.id)
        if feature.kind == 'sheet_base_flange':
            from UI.main.sheet_base_flange_dialog import open_sheet_base_flange
            return None if from_preview else lambda: open_sheet_base_flange(self, edit_id=feature.id)
        if feature.kind in PATH_PATTERN_KINDS:
            return None if from_preview else lambda: self.open_path_pattern(editing=feature)
        if feature.kind in ('rectangular_pattern', 'circular_pattern') and 'body_pattern_options' in feature.parameters:
            return None if from_preview else lambda: self.open_body_pattern(feature.kind.removesuffix('_pattern'),
                                                                            editing=feature)
        if feature.kind == 'loft':
            return lambda: self.edit_loft(feature.id)
        if feature.kind == 'pipe':
            return None if feature.suppressed else lambda: self.open_pipe(editing=feature)
        if feature.kind == 'coil':
            return None if feature.suppressed else lambda: self.open_coil(editing=feature)
        if SplitBodyDialog.can_edit(graph, feature):
            return None if from_preview else lambda: self.edit_split_body(feature.id)
        if SplitFaceDialog.can_edit(graph, feature):
            return lambda: self.edit_split_face(feature.id)
        if SolidDetailDialog.can_edit_thread(graph, feature):
            return lambda: self.edit_thread(feature.id)
        if feature.kind in ('extrude', 'revolve', 'sweep'):
            return lambda: self.edit_profile_operation(feature)
        if feature.kind in ('planar_sketch', 'rectangle_sketch', 'spatial_sketch'):
            return None if from_preview else lambda: self.edit_project_sketch(feature)
        if self.can_edit_feature(feature):
            return lambda: self.edit_feature_settings(feature)
        return None

    def preview_edit_target(self, item):
        if self.timeline_preview is None:
            return None
        graph = self.action_manager.parametric_graph
        feature_id = item.data(QtCore.Qt.UserRole)
        if (graph is None or not feature_id
                or not 0 < self.timeline_widget.row(item) <= self.timeline_widget.marker_row):
            return None
        feature = next((feature for feature in graph.features if feature.id == feature_id), None)
        if feature is None:
            return None
        return self.timeline_feature_editor(feature, graph)

    def add_insert_sketch_menu(self, menu):
        submenu = menu.addMenu(tool_icon('sketch'), 'Insert Sketch at Marker')
        for origin in ('XY', 'XZ', 'YZ'):
            submenu.addAction(origin, lambda _checked=False, plane=origin: self.insert_origin_sketch_at_marker(plane))
        face = submenu.addAction('Planar Face…', self.begin_sketch_face_pick)
        face.setObjectName('timelineInsertSketchFace')
        face.setEnabled(self.can_pick_sketch_face())
        return submenu

    def _prepare_marker_insertion(self):
        # The dedicated insertion tools pick geometry on a preview actor.
        # Reopen it on demand so the ordinary tools remain usable between edits.
        if not self.can_move_history_marker():
            return False
        marker = getattr(self.action_manager, 'marker_edit', None)
        if marker is not None:
            self.move_history_marker(marker.step)
        return self.timeline_preview is not None

    def can_pick_sketch_face(self):
        return self.can_insert_timeline_move()

    def begin_sketch_face_pick(self):
        if not self._prepare_marker_insertion() or not self.can_pick_sketch_face():
            return False
        self.pause_history_playback()
        self.timeline_preview.set_face_picking(True)
        self.action_manager.operation_scene_click = self.pick_sketch_face_at_marker
        self.report_status('Select a planar face on the rolled-back body. Esc cancels face selection.')
        return True

    def cancel_sketch_face_pick(self):
        preview = self.timeline_preview
        if preview is None or self.action_manager.operation_scene_click != self.pick_sketch_face_at_marker:
            return False
        self.action_manager.operation_scene_click = None
        preview.set_face_picking(False)
        return True

    def pick_sketch_face_at_marker(self):
        if not self.can_pick_sketch_face():
            return False
        manager = self.action_manager
        preview = self.timeline_preview
        picker = manager._pick_actor([preview.actor], tolerance=.004)
        face = preview.picked_face(picker)
        if face is None:
            return False
        index, point = face
        if not manager.is_historical_planar_face(self.timeline_widget.marker_row, index):
            self.report_status('Choose a planar face on the rolled-back body.')
            return False
        return self.insert_sketch_at_marker(lambda step: manager.insert_face_sketch(step, index, point))

    def insert_origin_sketch_at_marker(self, origin):
        if not self._prepare_marker_insertion():
            return False
        preview, manager = self.timeline_preview, self.action_manager
        displayed = None
        if (manager.auto_project_coplanar_geometry and preview is not None
                and preview.graph is manager.parametric_graph and preview.solid_id is not None):
            displayed = preview.solid_id, preview.displayed_face_ids()
        return self.insert_sketch_at_marker(
            lambda step: manager.insert_origin_sketch(step, origin, displayed=displayed))

    def insert_sketch_at_marker(self, create_sketch):
        if self.timeline_preview is None or not self.can_move_history_marker():
            return False
        manager = self.action_manager
        original = manager.parametric_graph
        step = self.timeline_widget.marker_row
        self.history_preview_action.setChecked(False)
        try:
            create_sketch(step)
        except (ValueError, RuntimeError) as exc:
            self.move_history_marker(step)
            self.report_status(str(exc))
            return False
        self._insert_sketch_return = original, step, manager.history_edit_graph.to_data()
        self.action_manager_ui.activate_scetch_mode(self.tool_tabs, 'sketch')
        return True

    def can_insert_timeline_move(self):
        if self.timeline_preview is None:
            manager = self.action_manager
            return (getattr(manager, 'marker_edit', None) is not None and manager.current_part is not None
                    and self.can_move_history_marker())
        return bool(self.timeline_preview.solid_id is not None
                    and self.timeline_preview.actor is not None and self.can_move_history_marker())

    def add_insert_move_action(self, menu):
        action = menu.addAction(tool_icon('move'), 'Move at Marker…', self.insert_move_at_marker)
        action.setEnabled(self.can_insert_timeline_move())
        return action

    def insert_move_at_marker(self):
        from UI.main.timeline_move_dialog import TimelineMoveDialog
        if not self._prepare_marker_insertion() or not self.can_insert_timeline_move():
            return False
        self.cancel_sketch_face_pick()
        self.pause_history_playback()
        preview = self.timeline_preview
        step = self.timeline_widget.marker_row
        dialog = TimelineMoveDialog(preview, step, self.action_manager.document_units)
        self._history_move_open = True
        self.timeline_widget.setEnabled(False)
        self.update_timeline_controls()
        try:
            result = self.panel_inputs.exec_dialog(dialog)
        finally:
            dialog.reset_preview()
            self.timeline_widget.setEnabled(True)
            self._history_move_open = False
            self.update_timeline_controls()
        if result != QtWidgets.QDialog.Accepted or dialog.candidate is None:
            return False
        if self.action_manager.parametric_graph is not preview.graph:
            self.report_status('The model changed while inserting this operation.')
            return False
        candidate = dialog.candidate
        self.history_preview_action.setChecked(False)
        try:
            self.action_manager.install_parametric_graph(candidate, preserve_camera=True, insert_at=step)
        except (ValueError, RuntimeError) as exc:
            self.move_history_marker(step)
            self.report_status(str(exc))
            return False
        self.report_status('Move inserted. Later operations were rebuilt.')
        return True

    def can_insert_timeline_fillet(self):
        if not self.can_insert_timeline_move():
            return False
        if self.timeline_preview is None:
            return len(self.action_manager.current_part.solids()) == 1
        return len(self.timeline_preview.graph.results[self.timeline_preview.solid_id].solids()) == 1

    def add_insert_fillet_action(self, menu):
        action = menu.addAction(tool_icon('fillet'), 'Fillet at Marker…', self.insert_fillet_at_marker)
        action.setEnabled(self.can_insert_timeline_fillet())
        return action

    def can_insert_timeline_chamfer(self):
        return (self.can_insert_timeline_fillet()
                and self.action_manager.active_component_occurrence is None
                and 0 < self.timeline_widget.marker_row < self.timeline_widget.count() - 1)

    def add_insert_chamfer_action(self, menu):
        action = menu.addAction(tool_icon('chamfer'), 'Chamfer at Marker…', self.insert_chamfer_at_marker)
        action.setEnabled(self.can_insert_timeline_chamfer())
        return action

    def insert_fillet_at_marker(self):
        return self._insert_edge_treatment_at_marker(chamfer=False)

    def insert_chamfer_at_marker(self):
        return self._insert_edge_treatment_at_marker(chamfer=True)

    def _insert_edge_treatment_at_marker(self, *, chamfer):
        from UI.main.timeline_fillet_dialog import TimelineFilletDialog
        permitted = self.can_insert_timeline_chamfer if chamfer else self.can_insert_timeline_fillet
        if not self._prepare_marker_insertion() or not permitted():
            return False
        self.cancel_sketch_face_pick()
        self.pause_history_playback()
        preview = self.timeline_preview
        step = self.timeline_widget.marker_row
        manager = self.action_manager
        dialog = TimelineFilletDialog(preview, step, manager, chamfer=chamfer)
        self._history_move_open = True
        self.timeline_widget.setEnabled(False)
        manager.operation_scene_click = dialog.scene_click
        preview.set_face_picking(True)
        self.update_timeline_controls()
        try:
            result = self.panel_inputs.exec_dialog(dialog)
        finally:
            dialog.reset_preview()
            preview.set_face_picking(False)
            manager.operation_scene_click = None
            self.timeline_widget.setEnabled(True)
            self._history_move_open = False
            self.update_timeline_controls()
        if result != QtWidgets.QDialog.Accepted or dialog.candidate is None:
            return False
        if manager.parametric_graph is not preview.graph:
            self.report_status('The model changed while inserting this operation.')
            return False
        self.history_preview_action.setChecked(False)
        try:
            manager.install_parametric_graph(dialog.candidate, preserve_camera=True, insert_at=step)
        except (ValueError, RuntimeError) as exc:
            self.move_history_marker(step)
            self.report_status(str(exc))
            return False
        name = 'Chamfer' if chamfer else 'Fillet'
        self.report_status(f'{name} inserted. Later operations were rebuilt.')
        return True

    def history_preview_context_menu(self, item, position):
        row = self.timeline_widget.row(item)
        menu = QtWidgets.QMenu(self.timeline_widget)
        if self.preview_edit_target(item) is not None:
            edit = menu.addAction('Edit Feature')
            edit.setObjectName('timelineEditFeature')
            edit.triggered.connect(lambda: self.edit_from_history_preview(item))
            menu.addSeparator()
        preview = self.timeline_preview
        graph = self.action_manager.parametric_graph
        feature_id = item.data(QtCore.Qt.UserRole)
        if (graph is not None and preview is not None and preview.graph is graph
                and 0 < row <= self.timeline_widget.marker_row and feature_id in graph.results
                and any(feature.id == feature_id and feature.kind in DXF_SKETCH_KINDS for feature in graph.features)):
            export = menu.addAction(tool_icon('export_dxf'), 'Save As DXF…',
                                    lambda: self.save_sketch_dxf(feature_id, history_preview=preview))
            export.setObjectName('timelineExportHistoricalSketchDXF')
        menu.addAction('Roll History Marker Here', lambda: self.move_history_marker(row))
        menu.addAction('Edit at history marker', lambda: self.edit_at_history_marker())
        self.add_insert_sketch_menu(menu)
        self.add_insert_move_action(menu)
        self.add_insert_fillet_action(menu)
        self.add_insert_chamfer_action(menu)
        menu.addAction('Return to current model', lambda: self.history_preview_action.setChecked(False))
        self.execute_timeline_menu(menu, position)

    def edit_from_history_preview(self, item):
        if self.preview_edit_target(item) is None:
            return False
        manager = self.action_manager
        graph = manager.parametric_graph
        previous_row = self.timeline_widget.marker_row
        step = self.timeline_widget.row(item)
        if not self.edit_at_history_marker(step=step):
            return False
        marker = getattr(manager, 'marker_edit', None)

        def restore_preview():
            if marker is not None and manager.marker_edit is marker:
                leave_marker_edit(manager)
            if (manager.parametric_graph is graph and self.timeline_preview is None
                    and self.can_move_history_marker()):
                self.move_history_marker(previous_row)

        try:
            prefix = manager.parametric_graph
            edit = self.timeline_feature_editor(prefix.features[step - 1], prefix)
            if edit is None:
                restore_preview()
                return False
            edit()
        except (ValueError, RuntimeError) as exc:
            restore_preview()
            manager.status_callback(str(exc))
            return False
        dialog = getattr(self, 'active_operation_dialog', None)
        if dialog is None:
            if manager.sketch_editing:
                return True
            restore_preview()
            return manager.parametric_graph is not graph
        # The operation's own completion handler runs first, applying a rebuild or
        # unlocking the scene. Restore the marker only if the graph was not replaced.
        def finished(_result):
            if not getattr(dialog, 'reselecting_geometry', False):
                restore_preview()
        dialog.finished.connect(finished)
        return True

    def inspect_timeline_entry(self, item):
        if item.data(GROUP_ROLE) == 'collapsed':
            self.toggle_timeline_group_at(self.timeline_widget.row(item))
            return
        if self.timeline_preview is not None:
            self.edit_from_history_preview(item)
            return
        if self.action_manager.interaction_locked:
            return
        index = self.timeline_widget.row(item) - 1
        marker = getattr(self.action_manager, 'marker_edit', None)
        if marker is not None and index >= 0:
            if not self.can_move_history_marker():
                return
            self.move_history_marker(max(marker.step, index + 1))
            if self.action_manager.marker_edit is None:
                self.inspect_timeline_entry(self.timeline_widget.item(index + 1))
            return
        graph = self.action_manager.parametric_graph
        if graph is not None:
            if 0 <= index < len(graph.features):
                feature = graph.features[index]
                edit = self.timeline_feature_editor(feature, graph)
                if edit is not None:
                    try:
                        edit()
                    except ValueError as exc:
                        self.action_manager.status_callback(str(exc))
                    return
                text = json.dumps(feature.parameters, ensure_ascii=False, indent=2)
                self.show_timeline_parameters(feature.name, text)
            return
        entries = self.action_manager.timeline.entries
        if not 0 <= index < len(entries):
            return
        entry = entries[index]
        text = '\n'.join(f'{key}: {value}' for key, value in entry['parameters'].items()) or 'No parameters recorded.'
        self.show_timeline_parameters(entry['title'], text)

    def show_timeline_parameters(self, title, text):
        dialog = QtWidgets.QDialog()
        dialog.setWindowTitle(title)
        layout = QtWidgets.QVBoxLayout(dialog)
        details = QtWidgets.QPlainTextEdit()
        details.setReadOnly(True)
        details.setPlainText(text)
        layout.addWidget(details)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        self.panel_inputs.exec_dialog(dialog)

    def execute_timeline_menu(self, menu, position):
        return menu.exec(self.timeline_widget.viewport().mapToGlobal(position))

    def apply_timeline_suppression(self, graph, feature_ids, suppressed):
        manager = self.action_manager
        if manager.interaction_locked or manager.parametric_graph is not graph:
            return False
        candidate = graph.with_suppression(feature_ids, suppressed)
        if candidate is graph:
            return False
        manager.install_parametric_graph(candidate, allow_empty=True)
        widget = self.timeline_widget
        selection = QtCore.QItemSelection()
        indices = []
        for row in range(1, widget.count()):
            item = widget.item(row)
            if not item.isHidden() and item.data(QtCore.Qt.UserRole) in feature_ids:
                index = widget.indexFromItem(item)
                selection.select(index, index)
                indices.append(index)
        with QtCore.QSignalBlocker(widget):
            model = widget.selectionModel()
            if indices:
                model.setCurrentIndex(indices[0], QtCore.QItemSelectionModel.NoUpdate)
            model.select(selection, QtCore.QItemSelectionModel.ClearAndSelect)
        self.update_timeline_controls()
        return True

    def _component_context_notice(self):
        from UI.model.component_graph import COMPONENT_CONTEXT_UNSUPPORTED
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        return translate(COMPONENT_CONTEXT_UNSUPPORTED)

    def activate_component_context(self, occurrence):
        from UI.model.component_graph import active_component_creation

        if not self._direct_model_allowed():
            return False
        manager = self.action_manager
        graph = manager.parametric_graph
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        record = active_component_creation(graph, occurrence)
        if occurrence is not None and (record is None or graph.latest_solid is not manager.current_part):
            self.report_status(translate('The active component is no longer available.'))
            return False
        manager.active_component_occurrence = occurrence
        self._timeline_revealed = None
        self.model_browser.refresh(manager)
        if hasattr(self, 'timeline_widget'):
            self.apply_timeline_groups()
            self.update_timeline_controls()
        if record is None:
            self.report_status(translate('Root modeling context is active.'))
        else:
            self.report_status(translate('Active component: {name}. New bodies and reviewed component edits belong here.').format(
                name=record[1].definition.name))
        return True

    def open_placed_primitive(self, *, editing=None, default_kind='box', initial=None):
        from UI.main.placed_primitive_dialog import open_placed_primitive

        return open_placed_primitive(self, editing=editing, default_kind=default_kind, initial=initial)

    def open_primitive_command(self, kind):
        from UI.model.component_graph import active_component_creation

        if not self._direct_model_allowed():
            return False
        manager = self.action_manager
        graph = manager.parametric_graph
        occurrence = manager.active_component_occurrence
        record = active_component_creation(graph, occurrence)
        if (occurrence is not None and record is None
                or graph is not None and graph.latest_solid is not manager.current_part):
            self.report_status('The modeling context changed. Open the primitive command again.')
            return False
        dialog = PrimitiveDialog(manager, kind, self.window, parametric=graph is not None,
                                 context_name=record[1].definition.name if record is not None else None)
        if occurrence is None and (graph is not None or manager.current_part is None):
            text = getattr(getattr(self, 'shell_language', None), 'text', str)
            button = QtWidgets.QPushButton(text('Open placement options…'))
            button.setObjectName('primitivePlacementOptions')
            button.setToolTip(text('Carry the current size and center into the placement editor.'))
            dialog.layout().insertWidget(dialog.layout().indexOf(dialog.buttons), button)
            document = getattr(getattr(self, 'documents', None), 'current', None)

            def transfer():
                fields = (*dialog.dimensions, *dialog.position)
                if any(not field.hasAcceptableInput() for field in fields):
                    self.report_status(text('Enter valid numeric expressions before applying placement.'))
                    return
                for field in fields:
                    field.interpretText()
                initial = dialog.primitive_parameters()
                dialog.reject()

                def show():
                    if (getattr(getattr(self, 'documents', None), 'current', None) is document
                            and self.action_manager is manager and manager.parametric_graph is graph
                            and manager.active_component_occurrence is None and self._direct_model_allowed()):
                        self.open_placed_primitive(default_kind=kind, initial=initial)

                QtCore.QTimer.singleShot(0, show)

            button.clicked.connect(transfer)
        self.show_scene_operation(dialog, 'Create solid')
        return True

    def open_base_feature(self, *, editing=None):
        from UI.main.base_feature_dialog import BaseFeatureDialog

        manager = self.action_manager
        if not self._direct_model_allowed():
            return False
        if manager.active_component_occurrence is not None:
            self.report_status(self._component_context_notice())
            return False
        graph = manager.parametric_graph
        if editing is not None and (graph is None or graph.feature_step(editing.id) != editing
                                    or editing.id not in graph.results):
            self.report_status('Choose an active Base Feature.')
            return False
        translate = getattr(getattr(self, 'shell_language', None), 'text', None)
        try:
            dialog = BaseFeatureDialog(manager, self.window, editing=editing,
                                       hidden_body_ids=self.hidden_extrude_body_ids() or (), translate=translate)
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return False
        self.show_scene_operation(dialog, dialog.windowTitle())
        return True

    def begin_component_canvas_drag(self, pixel, alt):
        from UI.main.component_canvas_drag import begin_component_canvas_drag

        return begin_component_canvas_drag(self, pixel, allow_free=alt or self.preferences.get('component_drag', True))

    def _direct_model_allowed(self):
        manager = self.action_manager
        panel = getattr(self, 'panel_inputs', None)
        busy = ('interaction_locked', 'sketch_editing', 'pending_sketch', 'selecting_sketch_plane',
                'profile_selection_callback')
        return not (any(getattr(manager, state, None) for state in busy)
                    or getattr(self, 'timeline_preview', None) is not None
                    or getattr(panel, 'active_dialog', None) is not None)

    def change_document_modeling_mode(self):
        from UI.model.direct_document_mode import (
            direct_document_root,enter_direct_document,leave_direct_document,plan_direct_document,
        )
        manager=self.action_manager
        graph=manager.parametric_graph
        translate=getattr(getattr(self,'shell_language',None),'text',str)
        if graph is None or not self._direct_model_allowed() or manager.active_component_occurrence is not None:
            return False
        direct=direct_document_root(graph) is not None
        try:
            if direct:
                candidate=leave_direct_document(graph)
            else:
                plan=plan_direct_document(graph)
                candidate=enter_direct_document(graph)
                if not self.confirm_document_direct_mode(plan):
                    return False
            if manager.parametric_graph is not graph or not self._direct_model_allowed():
                return False
            if (recovery:=getattr(self,'recovery',None)) is not None:
                recovery.capture()
            manager.install_parametric_graph(candidate,preserve_camera=True,modeling_mode_switch=True)
            self.sync_document_modeling_mode()
            self.report_status(translate('Parametric Modeling Mode: new operations are recorded in the Timeline.'
                                         if direct else 'Direct Modeling Mode: solid edits no longer add Timeline steps.'))
            return True
        except (ValueError,RuntimeError) as exc:
            self.report_status(translate(str(exc)))
            return False

    def confirm_document_direct_mode(self,plan):
        translate=getattr(getattr(self,'shell_language',None),'text',str)
        dialog=QtWidgets.QMessageBox(self.window)
        dialog.setIcon(QtWidgets.QMessageBox.Warning)
        dialog.setWindowTitle(translate('Change to Direct Modeling Mode'))
        dialog.setText(translate('Replace the current solid history with a direct modeling base?'))
        dialog.setInformativeText(translate(
            'The native solids and {count} independent sketch/construction object(s) are retained. Earlier solid steps stop being editable; you can undo this change.'
        ).format(count=len(plan.retained)))
        if plan.removed:
            dialog.setDetailedText('\n'.join(item.name for item in plan.removed))
        apply=dialog.addButton(translate('Change Mode'),QtWidgets.QMessageBox.AcceptRole)
        cancel=dialog.addButton(QtWidgets.QMessageBox.Cancel)
        dialog.setDefaultButton(cancel)
        dialog.setEscapeButton(cancel)
        dialog.exec()
        return dialog.clickedButton() is apply

    def sync_document_modeling_mode(self):
        from UI.model.direct_document_mode import direct_document_root

        direct=direct_document_root(getattr(self.action_manager,'parametric_graph',None)) is not None
        printing=getattr(self,'printing_workspace',None)
        if (strip:=getattr(self,'timeline_strip',None)) is not None:
            strip.setVisible(not direct and (printing is None or printing.isHidden()))
        if (browser:=getattr(self,'model_browser',None)) is not None:
            translate=getattr(getattr(self,'shell_language',None),'text',str)
            # Status tip is separate from the filename/path tooltip.
            browser.document.setStatusTip(0,translate('Direct Modeling Mode' if direct else 'Parametric Modeling Mode'))

    def convert_timeline_prefix(self, graph, boundary_id):
        from UI.model.component_graph import COMPONENT_KINDS
        if any(feature.kind in COMPONENT_KINDS for feature in graph.features):
            self.report_status('Direct model conversion is unavailable while this history contains components.')
            return False
        manager = self.action_manager
        if manager.parametric_graph is not graph or not self._direct_model_allowed():
            return False
        plan = analyze_direct_model_cut(graph, boundary_id)
        if plan.blockers:
            self.show_timeline_dependencies(graph, boundary_id, blockers=plan.blockers)
            return False

        candidate = convert_to_direct_model(graph, boundary_id)
        if manager.parametric_graph is not graph:
            return False
        if not self.confirm_direct_model_conversion(plan):
            return False
        if manager.parametric_graph is not graph or not self._direct_model_allowed():
            return False

        # No model state changes before verification, explicit confirmation
        # and a second check that the source document is still current.
        if (recovery := getattr(self, 'recovery', None)) is not None:
            recovery.capture()
        manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True)
        for row in range(1, self.timeline_widget.count()):
            if (item := self.timeline_widget.item(row)).data(QtCore.Qt.UserRole) == boundary_id:
                self.timeline_widget.setCurrentItem(item)
                self.timeline_widget.scrollToItem(item)
                break
        self.report_status(f'Converted {len(plan.removed) + 1} step(s) to a direct modeling base.')
        return True

    def confirm_direct_model_conversion(self, plan):
        language = getattr(getattr(self, 'shell_language', None), 'text', lambda text: text)
        dialog = QtWidgets.QMessageBox(self.window)
        dialog.setIcon(QtWidgets.QMessageBox.Warning)
        dialog.setWindowTitle(language('Convert to DM Feature'))
        dialog.setTextFormat(QtCore.Qt.PlainText)
        dialog.setText(language('Replace {count} timeline step(s) with a direct modeling base?')
                       .format(count=len(plan.removed) + 1))
        dialog.setInformativeText(language(
            'The solid at “{name}” will keep its geometry, but parameters of the replaced '
            'steps will no longer be editable. {later} later step(s) stay parametric. '
            'You can undo the conversion.').format(name=plan.boundary.name, later=len(plan.retained)))
        dialog.setDetailedText(language('Steps replaced:') + '\n' +
                               '\n'.join(item.name for item in (*plan.removed, plan.boundary)))
        convert = dialog.addButton(language('Convert'), QtWidgets.QMessageBox.AcceptRole)
        cancel = dialog.addButton(QtWidgets.QMessageBox.Cancel)
        dialog.setDefaultButton(cancel)
        dialog.setEscapeButton(cancel)
        dialog.exec()
        return dialog.clickedButton() is convert

    def timeline_animate_joint_action(self, menu, feature, graph):
        from UI.model.component_graph import MOTION_JOINT_KINDS

        if feature.kind not in MOTION_JOINT_KINDS or feature.id not in graph.results:
            return None
        language = getattr(getattr(self, 'shell_language', None), 'text', lambda text: text)
        action = menu.addAction(language('Animate Joint…'))
        action.setObjectName('timelineAnimateJoint')
        action.setEnabled(self._direct_model_allowed())
        return action

    def animate_revolute_joint(self, feature_id):
        from UI.main.revolute_animation import animate_revolute_joint
        return animate_revolute_joint(self, feature_id)

    def animate_linked_joint(self, feature_id):
        from UI.main.linked_joint_animation import animate_linked_joint
        return animate_linked_joint(self, feature_id)

    def timeline_form_preflight_action(self, menu, feature, graph):
        from UI.model.form_body_preflight import FORM_BODY_PREFLIGHT_KINDS

        if feature.suppressed or feature.kind not in FORM_BODY_PREFLIGHT_KINDS:
            return None
        language = getattr(getattr(self, 'shell_language', None), 'text', str)
        action = menu.addAction(language('Repair Body…'))
        action.setObjectName('timelineRepairFormBody')
        action.setEnabled(self._direct_model_allowed()
                          and self.action_manager.parametric_graph is graph
                          and self.action_manager.active_component_occurrence is None)
        return action

    def parametric_context_menu(self, index, position):
        from UI.model.form_box_solid_output import FORM_BOX_SOLID_KIND

        graph = self.action_manager.parametric_graph
        feature = graph.features[index]
        menu = QtWidgets.QMenu(self.timeline_widget)
        edit_label = {'revolute_joint_circle': 'Drive Revolute Joint…',
                      'slider_joint_axis': 'Drive Slider Joint…',
                      'cylindrical_joint_axis': 'Drive Cylindrical Joint…',
                      'pin_slot_joint_orthogonal': 'Drive Pin-Slot Joint…',
                      'ball_joint_center': 'Drive Ball Joint…',
                      'planar_joint_face': 'Drive Planar Joint…',
                      'motion_link_scalar_pair': 'Edit Motion Link…',
                      'tangent_slider_relationship': 'Edit Tangent Relationship',
                      'assembly_pose_preset': 'Preview Position Preset…',
                      'base_feature': 'Edit Base Feature',
                      'material_body_identity': 'Repair Material Assignments…',
                      FORM_BOX_SOLID_KIND: 'Edit Original Form…',
                      'local_component_instance': 'Edit Linked Position…',
                      'external_component_reference': 'Edit External Position…',
                      DERIVE_KIND: 'Update Derived Bodies from File…',
                      PARAMETER_PIN_KIND: 'Update Derived Parameters from File…',
                      DERIVE_SKETCH_KIND: 'Update Derived Sketch from File…'}.get(feature.kind, 'Edit Feature')
        if feature.kind in ('material_body_identity', FORM_BOX_SOLID_KIND):
            edit_label = getattr(getattr(self,'shell_language',None),'text',str)(edit_label)
        feature_action = menu.addAction(tool_icon(feature.kind), edit_label) if self.can_edit_feature(feature) else None
        animate_joint = self.timeline_animate_joint_action(menu, feature, graph)
        form_preflight = self.timeline_form_preflight_action(menu, feature, graph)
        form_current = self._model_edit_baseline(self.action_manager, graph) if form_preflight is not None else None
        contact_drive = None
        if feature.kind == 'slider_joint_axis':
            from UI.model.slider_contact_drive import offers_slider_contact_drive

            if offers_slider_contact_drive(graph, feature):
                language = getattr(getattr(self, 'shell_language', None), 'text', str)
                contact_drive = menu.addAction(language('Drive Slider with Contacts…'))
                contact_drive.setObjectName('timelineSliderContactDrive')
                contact_drive.setEnabled(self._direct_model_allowed()
                                         and self.action_manager.active_component_occurrence is None)
        drive_tangent = None
        if (feature.kind == 'tangent_slider_relationship' and feature.id in graph.results
                and feature.parameters.get('driver')):
            translate = getattr(getattr(self, 'shell_language', None), 'text', str)
            drive_tangent = menu.addAction(translate('Drive Tangent Relationship'))
            drive_tangent.setObjectName('timelineDriveTangent')
            drive_tangent.setEnabled(self._direct_model_allowed()
                                     and self.action_manager.active_component_occurrence is None)
        animate_link = None
        if feature.kind == 'motion_link_scalar_pair' and feature.id in graph.results:
            language = getattr(getattr(self, 'shell_language', None), 'text', lambda text: text)
            animate_link = menu.addAction(language('Animate Linked Joints…'))
            animate_link.setObjectName('timelineAnimateLinkedJoints')
            animate_link.setEnabled(self._direct_model_allowed()
                                    and self.action_manager.active_component_occurrence is None)
        show_result = menu.addAction(tool_icon('timeline_first'), 'Roll History Marker Here')
        result = graph.results.get(feature.id)
        convert = None
        if feature.kind != 'frozen_body' and result is not None and hasattr(result, 'solids') and result.solids():
            convert = menu.addAction(tool_icon('direct_model'), 'Convert to DM Feature')
            convert.setObjectName('timelineConvertToDirect')
            convert.setEnabled(self._direct_model_allowed())
        grouping = menu.addMenu('Timeline group')
        group_document = self.timeline_group_document()
        create_group = None
        group_actions=[]
        group = next((group for group in getattr(self, 'timeline_groups', ()) if feature.id in group['features']), None)
        if group is not None and self.timeline_widget.item(index + 1).data(GROUP_ROLE) == 'collapsed':
            menu.deleteLater()
            self.collapsed_timeline_group_menu(index + 1, position)
            return
        if group is None:
            if len(self.timeline_group_selection(feature.id)) >= 2:
                create_group = menu.addAction('Create Group', lambda: self.create_timeline_group(
                    feature.id, context=(graph, group_document)))
        else:
            group_actions.append(grouping.addAction('Expand' if group['collapsed'] else 'Collapse',
                lambda: self.change_timeline_group_visibility(group, graph, group_document)))
            group_actions.append(self.add_timeline_group_edit_menu(grouping,group))
            group_actions.append(grouping.addAction('Rename…', lambda: self.rename_timeline_group(
                group, context=(graph, group_document))))
            group_actions.append(grouping.addAction('Ungroup', lambda: self.expand_timeline_group(
                group, graph, group_document)))
        sketch_action = menu.addAction('Edit sketch in scene') if feature.kind in ('planar_sketch', 'rectangle_sketch', 'spatial_sketch') else None
        translate = getattr(getattr(self, 'shell_language', None), 'text', str)
        from UI.model.lost_sketch_support import has_lost_sketch_support
        redefine_plane_action = (menu.addAction(translate('Redefine Sketch Plane…'))
                                 if feature.kind == 'planar_sketch' and (feature.id in graph.results or has_lost_sketch_support(graph,feature.id)) else None)
        if redefine_plane_action is not None:
            redefine_plane_action.setEnabled(self._direct_model_allowed())
        export_dxf_action = (menu.addAction(tool_icon('export_dxf'), 'Save As DXF…')
                             if result is not None and feature.kind in DXF_SKETCH_KINDS else None)
        loft_action = menu.addAction('Edit Loft') if feature.kind == 'loft' else None
        if loft_action is not None:
            loft_action.setEnabled(feature.id in graph.results)
        operation_action = (menu.addAction(f'Edit {feature.kind.title()}')
                            if feature.kind in ('extrude', 'revolve', 'sweep') else None)
        if operation_action is not None:
            operation_action.setEnabled(feature.id in graph.results)
        combine_action = menu.addAction('Edit Combine') if feature.kind == 'combine' else None
        if combine_action is not None:
            combine_action.setEnabled(feature.id in graph.results)
        split_face_action = menu.addAction('Edit Split Face') if feature.kind == 'split_face' else None
        is_construction_pattern = (feature.kind == 'construction_pattern'
                                   or feature.parameters.get('method') == 'construction_pattern_instance')
        is_native_mirror = (feature.kind in ('construction_mirror', 'material_mirror')
                            or feature.parameters.get('method') == 'construction_mirror_instance')
        mirror_action = menu.addAction('Edit Mirror') if is_native_mirror else None
        pattern_action = (menu.addAction('Edit Construction Pattern') if is_construction_pattern
                          else menu.addAction('Edit Feature Pattern') if feature.kind == 'feature_pattern' else None)
        thread_action = menu.addAction('Edit Thread') if SolidDetailDialog.can_edit_thread(graph, feature) else None
        if mirror_action is not None:
            mirror_action.setEnabled(self._direct_model_allowed())
        if split_face_action is not None:
            split_face_action.setEnabled(SplitFaceDialog.can_edit(graph, feature))
        relink_action = menu.addAction('Relink sketch geometry…') if feature.parameters.get('links') else None
        fallback_action = menu.addAction('Edit sketch in panel') if feature.kind == 'planar_sketch' else None
        profiles_action = menu.addAction('Show sketch profiles') if feature.kind == 'planar_sketch' else None
        reselect_text = {'extrude': 'Reselect extrusion profile', 'revolve': 'Reselect revolution profile',
                         'sweep': 'Reselect sweep profile'}
        reselect_action = (menu.addAction(reselect_text[feature.kind])
                           if feature.kind in reselect_text and not {'profile_faces', 'curves'}.intersection(feature.parameters) else None)
        repair_action = menu.addAction('Reselect Geometry…') if any(reference_slots(feature.parameters)) else None
        edit_action = (menu.addAction('Edit parameters (JSON)')
                       if feature.kind not in ('rigid_joint_as_built', 'motion_link_scalar_pair', 'base_feature', 'material_body_identity', FORM_BOX_SOLID_KIND, *DERIVED_KINDS, DERIVE_SKETCH_KIND, PARAMETER_PIN_KIND)
                       and not (is_construction_pattern or is_native_mirror) else None)
        rename_action = menu.addAction('Rename')
        selected = {item.data(QtCore.Qt.UserRole) for item in self.timeline_widget.selectedItems()
                    if not item.isHidden()}
        selected.discard(None)
        if feature.id not in selected:
            selected = {feature.id}
        state_labels = (('Suppress Selected', 'Unsuppress Selected') if len(selected) > 1
                        else ('Suppress Features', 'Unsuppress Features'))
        roots = {item.suppressed for item in graph.features if item.id in selected}
        suppression_actions = {}
        for active_state, label in zip((False, True), state_labels):
            if active_state in roots:
                action = menu.addAction(label)
                action.setObjectName('timelineSuppress' if not active_state else 'timelineUnsuppress')
                suppression_actions[action] = not active_state
        left_action = menu.addAction('Move earlier')
        right_action = menu.addAction('Move later')
        profile_source = next((item for item in graph.features if item.id == feature.input_id
                               and item.kind in ('planar_sketch', 'rectangle_sketch', 'spatial_sketch')
                               and item.id in graph.results), None)
        edit_profile = menu.addAction(tool_icon('sketch'), 'Edit Profile Sketch') if profile_source else None
        delete = menu.addAction(tool_icon('delete_body'), 'Delete')
        browser_key = self.timeline_browser_key(feature, graph)
        selection_set = (menu.addAction(tool_icon('save_selection_set'), 'Create Selection Set')
                         if browser_key and hasattr(self, 'selection_sets') else None)
        find_browser = menu.addAction(tool_icon('browser'), 'Find in Browser') if browser_key else None
        shape = self.timeline_feature_shape(feature, graph)
        find_window = menu.addAction(tool_icon('fit'), 'Find in Window') if shape is not None else None
        specialized = next((action for action in (operation_action, loft_action, split_face_action,
                                                   combine_action, thread_action, pattern_action, mirror_action, sketch_action)
                            if action is not None), None)
        primary_edit = specialized or feature_action
        extra_settings = feature_action if specialized is not None else None
        if primary_edit is not None:
            primary_edit.setObjectName('timelineEditOriginalForm' if feature.kind == FORM_BOX_SOLID_KIND else 'timelineEditFeature')
            primary_edit.setText(edit_label)
            primary_edit.setIcon(tool_icon(feature.kind))
        if extra_settings is not None:
            extra_settings.setText('Edit Feature Settings…')
        detach_derive = None
        if feature.kind in (DERIVE_KIND, DERIVE_SKETCH_KIND, PARAMETER_PIN_KIND) and feature.id in graph.results:
            detach_derive = menu.addAction(tool_icon('break_link'), 'Break Derived Sketch Link…'
                                           if feature.kind == DERIVE_SKETCH_KIND else 'Break Derived Parameter Link…'
                                           if feature.kind == PARAMETER_PIN_KIND else 'Break Derive Link…')
            detach_derive.setEnabled(self._direct_model_allowed())
        from UI.main.drawing_view_position import POSITIONABLE_DRAWING_VIEWS, position_drawing_view
        position_view = None
        if feature.kind in POSITIONABLE_DRAWING_VIEWS and feature.id in graph.results:
            position_view = menu.addAction('Position Drawing View on Sheet…')
            position_view.setObjectName('timelinePositionDrawingView')
            position_view.setEnabled(self._direct_model_allowed())
        edits = [action for action in (primary_edit, position_view, detach_derive, animate_joint, animate_link,
                                       contact_drive, edit_profile, form_preflight) if action is not None]
        groups = [[action for action in (selection_set, create_group) if action is not None],
                  edits + [rename_action], [delete],
                  [export_dxf_action] if export_dxf_action is not None else [],
                  [show_result, *([convert] if convert is not None else []), *suppression_actions],
                  [action for action in (find_browser, find_window) if action is not None]]
        advanced = QtWidgets.QMenu('More Timeline Actions', menu)
        menu.removeAction(grouping.menuAction())
        for action in (grouping.menuAction() if group is not None else None, extra_settings, redefine_plane_action, relink_action, fallback_action, profiles_action,
                       reselect_action, repair_action, edit_action, left_action, right_action):
            if action is not None:
                menu.removeAction(action)
                advanced.addAction(action)
        for action in (selection_set, create_group, *edits, rename_action, delete, export_dxf_action,
                       show_result, convert, *suppression_actions, find_browser, find_window):
            if action is not None:
                menu.removeAction(action)
        for actions in (group for group in groups if group):
            if menu.actions():
                menu.addSeparator()
            for action in actions:
                menu.addAction(action)
        advanced.addSeparator()
        advanced.addAction('Find Feature in Timeline…', self.find_timeline_feature)
        advanced.addAction('Timeline Dependencies…', lambda: self.show_timeline_dependencies(graph, feature.id))

        advanced.addAction(tool_icon('compute_all'), 'Timeline Compute Time…', self.show_timeline_compute_time)
        menu.addSeparator()
        menu.addMenu(advanced)
        chosen = self.execute_timeline_menu(menu, position)
        if chosen is None:
            return
        try:
            if chosen == create_group or chosen in group_actions:
                return
            if form_preflight is not None and chosen == form_preflight:
                if (form_preflight.isEnabled() and form_current() and self._direct_model_allowed()
                        and self.action_manager.active_component_occurrence is None):
                    self.open_form_body_preflight(feature_id=feature.id)
                return
            if animate_joint is not None and chosen == animate_joint:
                self.animate_revolute_joint(feature.id)
                return
            if contact_drive is not None and chosen == contact_drive:
                from UI.main.slider_contact_drive import open_slider_contact_drive

                open_slider_contact_drive(self, feature.id)
                return
            if drive_tangent is not None and chosen == drive_tangent:
                self.open_tangent_drive(feature.id)
                return
            if animate_link is not None and chosen == animate_link:
                self.animate_linked_joint(feature.id)
                return
            if chosen in suppression_actions:
                self.apply_timeline_suppression(graph, selected, suppression_actions[chosen])
                return
            if detach_derive is not None and chosen == detach_derive:
                prefix = {DERIVE_SKETCH_KIND: 'derive_sketch', PARAMETER_PIN_KIND: 'derive_parameters'}.get(feature.kind, 'derive')
                return self.run_browser_command(f'{prefix}:detach:{feature.id}')
            if feature_action is not None and chosen == feature_action:
                self.edit_feature_settings(feature)
                return
            if chosen == show_result:
                self.move_history_marker(index + 1)
                return
            if convert is not None and chosen == convert:
                self.convert_timeline_prefix(graph, feature.id)
                return
            if chosen == export_dxf_action:
                self.save_sketch_dxf(feature.id)
                return
            if position_view is not None and chosen == position_view:
                position_drawing_view(self, feature.id)
                return
            if redefine_plane_action is not None and chosen == redefine_plane_action:
                self.redefine_project_sketch_plane(feature.id)
                return
            if chosen == edit_profile:
                self.edit_project_sketch(profile_source)
                return
            if chosen == delete:
                removed = graph.deletion_order(feature.id)
                dependents = [item.name for item in removed if item.id != feature.id]
                if (self.confirm_browser_deletion(feature.name, dependents, 'These dependent steps will also be deleted.')
                        and self.action_manager.parametric_graph is graph):
                    self.action_manager.install_parametric_graph(graph.without_features(removed), allow_empty=True)
                return
            if chosen == selection_set:
                self.select_project_objects([browser_key])
                self.selection_sets.save_selected()
                return
            if chosen == find_browser:
                self.browser_toggle.setChecked(True)
                self.select_project_objects([browser_key])
                if panel := getattr(self, 'browser_panel', None):
                    panel.reveal_object(browser_key)
                else:
                    self.model_browser.scrollToItem(self.model_browser.object_rows[browser_key])
                return
            if chosen == find_window:
                box = shape.bounding_box()
                self.plotter.reset_camera(bounds=(box.min.X, box.max.X, box.min.Y, box.max.Y, box.min.Z, box.max.Z))
                self.plotter.render()
                return
            if thread_action is not None and chosen == thread_action:
                self.edit_thread(feature.id)
                return
            if mirror_action is not None and chosen == mirror_action:
                saved = graph.feature_step(feature.input_id) if feature.kind.startswith('datum_') else feature
                if saved and saved.id in graph.results:
                    self.open_entity_mirror(editing=saved)
                return
            if pattern_action is not None and chosen == pattern_action:
                if is_construction_pattern:
                    current = graph.feature_step(feature.input_id) if feature.kind != 'construction_pattern' else feature
                    if current is not None:
                        self.open_construction_pattern(editing=current)
                else:
                    self.open_feature_pattern(feature=feature)
                return
            if repair_action is not None and chosen == repair_action:
                self.open_reference_repair(feature)
                return
            if loft_action is not None and chosen == loft_action:
                self.edit_loft(feature.id)
                return
            if operation_action is not None and chosen == operation_action:
                self.edit_profile_operation(feature)
                return
            if feature.kind == 'spatial_sketch' and chosen == sketch_action:
                self.open_spatial_sketch(feature)
                return
            if split_face_action is not None and chosen == split_face_action:
                self.edit_split_face(feature.id)
                return
            if combine_action is not None and chosen == combine_action:
                manager = self.action_manager
                if manager.interaction_locked or manager.sketch_editing or manager.pending_sketch or manager.selecting_sketch_plane:
                    raise ValueError('Finish or cancel the active scene operation first.')
                translate = getattr(getattr(self, 'shell_language', None), 'text', None)
                self.show_scene_operation(CombineDialog(manager, self.window, feature_id=feature.id, translate=translate), 'Edit Combine')
                return
            if profiles_action is not None and chosen == profiles_action:
                self.action_manager.show_parametric_profiles(feature.id, append=True)
                self.model_browser.refresh(self.action_manager)
                self.action_manager.status_callback('Click a sketch profile, then choose Extrude or Revolve.')
                return
            if reselect_action is not None and chosen == reselect_action:
                self.reselect_feature_profile(feature.id)
                return
            if (sketch_action is not None and chosen == sketch_action) or (relink_action is not None and chosen == relink_action):
                self.edit_project_sketch(feature)
                if chosen == relink_action:
                    self.manage_sketch_link(relink=True)
                return
            if chosen == rename_action:
                self.rename_browser_object(('feature', feature.id), feature.name)
                return
            candidate = FeatureGraph.from_data(graph.to_data())
            if chosen == fallback_action and fallback_action is not None:
                dialog = ParametricSketchDialog(candidate, feature.id, self.window, self.panel_inputs)
                if self.panel_inputs.exec_dialog(dialog) != QtWidgets.QDialog.Accepted:
                    return
                candidate = dialog.graph
            elif chosen == edit_action:
                parameters = feature.parameters
                saved_links = {link['id']: link for link in parameters.get('links', [])}
                if saved_links:
                    parameters = {**parameters, 'links': [
                        {key: value for key, value in link.items() if key != 'fallback'} for link in saved_links.values()
                    ]}
                text, ok = self.panel_inputs.getMultiLineText(self.window, 'Edit parameters',
                    'Feature parameters (JSON):', json.dumps(parameters, ensure_ascii=False, indent=2))
                if not ok: return
                value = json.loads(text)
                if not isinstance(value, dict): raise ValueError('Parameters must be a JSON object.')
                for link in value.get('links', []):
                    if not isinstance(link, dict):
                        continue
                    saved = saved_links.get(link.get('id'))
                    if saved and 'fallback' in saved and link == {key: data for key, data in saved.items() if key != 'fallback'}:
                        link['fallback'] = saved['fallback']
                candidate.edit(feature.id, parameters=value)
            elif chosen in (left_action, right_action):
                candidate.reorder(feature.id, index + (-1 if chosen == left_action else 1))
            self.action_manager.install_parametric_graph(candidate)
        except Exception as exc:
            if not self.offer_reference_repair(exc):
                QtWidgets.QMessageBox.warning(self.window, 'Parametric rebuild', str(exc))

    def timeline_browser_key(self, feature, graph):
        rows = getattr(getattr(self, 'model_browser', None), 'object_rows', {})
        for key in (('tangent_relationship', feature.id), ('motion_link', feature.id), ('joint', feature.id), ('sketch', feature.id), ('datum', feature.id)):
            if key in rows:
                return key
        names = graph.body_names.get(graph.latest_solid_id, ())
        identity = f'body:{feature.id}'
        for index, name in enumerate(names):
            if name and (name == identity or name.startswith(identity + ':')) and ('body', index) in rows:
                return ('body', index)
        return None

    @staticmethod
    def timeline_feature_shape(feature, graph):
        shape = graph.results.get(feature.id)
        if isinstance(shape, SurfaceBody):
            return shape.face
        if isinstance(shape, SewnSurfaceBody):
            return shape.shell
        if hasattr(shape, 'bounding_box'):
            return shape
        if hasattr(shape, 'profiles'):
            from UI.model.sketch_projection_curves import projectable_sketch_curves
            from build123d import Compound
            edges = [edge for _, edge in projectable_sketch_curves(shape)]
            if edges:
                return Compound(children=edges)
        return None

    def hidden_extrude_body_ids(self):
        browser = getattr(self, 'model_browser', None)
        manager = self.action_manager
        graph = manager.parametric_graph
        hidden = getattr(browser, 'hidden_bodies', None)
        if graph is None or not isinstance(hidden, (set, frozenset)):
            return None
        names = graph.body_names.get(graph.latest_solid_id, ())
        saved = getattr(browser, 'hidden_body_ids', ())
        return frozenset([*saved, *(name for i, name in enumerate(names) if i in hidden)])

    def edit_profile_operation(self, feature):
        manager = self.action_manager
        if manager.interaction_locked or manager.sketch_editing or manager.pending_sketch or manager.selecting_sketch_plane:
            raise ValueError('Finish or cancel the active scene operation first.')
        if feature.kind == 'sweep':
            translate = getattr(getattr(self, 'shell_language', None), 'text', None)
            dialog = SweepDialog(manager, self.window, feature=feature,
                                 hidden_body_ids=self.hidden_extrude_body_ids() or (),
                                 hidden_surface_ids=getattr(getattr(self,'surface_body_scene',None),'hidden',()), translate=translate)
        else:
            from UI.main.profile_operation_history import ProfileOperationHistory
            history = ProfileOperationHistory(manager, feature, hidden_body_ids=self.hidden_extrude_body_ids(),
                                              translate=getattr(getattr(self, 'shell_language', None), 'text', None))
            try:
                dialog = history.dialog(self.window)
            except Exception:
                history.close()
                raise
        self.show_scene_operation(dialog, dialog.windowTitle())

    def can_edit_feature(self, feature):
        from UI.model.form_box_solid_output import FORM_BOX_SOLID_KIND, editable_source_of_finished_form

        if feature.kind == FORM_BOX_SOLID_KIND:
            manager = self.action_manager
            if manager.active_component_occurrence is not None or not self._direct_model_allowed():
                return False
            try:
                editable_source_of_finished_form(manager.parametric_graph, feature.id, manager.current_part)
            except (ValueError, RuntimeError):
                return False
            return True
        if feature.kind == 'material_body_identity':
            from UI.model.material_body_identity import material_repair_visible

            manager=self.action_manager
            return (manager.active_component_occurrence is None and self._direct_model_allowed()
                    and material_repair_visible(manager.parametric_graph,feature.id))
        if feature.kind == MESH_COMPONENT_POSE:
            from UI.model.mesh_component_motion import mesh_pose_is_editable
            return mesh_pose_is_editable(self.action_manager.parametric_graph, feature)
        if feature.kind in ('component_position_set', 'component_rigid_position_set'):
            from UI.main.component_position_set import position_set_is_editable
            return position_set_is_editable(self.action_manager.parametric_graph, feature)
        return (feature.id in self.action_manager.parametric_graph.results
                and feature.kind not in ('extrude', 'revolve', 'sweep', 'pipe', 'loft', 'coil', 'split_face', 'combine',
                                         'planar_sketch', 'rectangle_sketch', 'spatial_sketch',
                                         'frozen_body', 'derived_solid_local', 'local_component_from_external', 'delete_body', 'remove_objects', 'remove_selected_root_body', 'remove_construction_plane', 'rigid_joint_as_built',
                                         RESTORE_OUTER_TRIM_KIND, SPLIT_TRIM_SURFACE_KIND, UNSTITCH_SURFACE_KIND,
                                         UNTRIM_KIND, PATCH_KIND))

    def edit_feature_settings(self, feature):
        from UI.model.form_box_solid_output import FORM_BOX_SOLID_KIND

        if feature.kind == FORM_BOX_SOLID_KIND:
            return self.open_finished_form_source(feature.id)
        if feature.kind == 'material_body_identity':
            from UI.main.material_identity_repair_dialog import repair_material_body_identities

            return repair_material_body_identities(self,feature.id)
        if feature.kind in (POLYGON_SPLINE_SIDE_KIND,BEZIER_POLYGON_CONTINUE_KIND):
            return self.open_polygonal_spline_range(edit_id=feature.id)
        if feature.parameters.get('method')=='component_local_datum':
            return self.open_component_datum(editing=feature)
        if feature.kind == MESH_COMPONENT_POSE:
            from UI.main.mesh_component_motion_dialog import position_mesh_component
            return position_mesh_component(self, editing=feature)
        if feature.kind == 'placed_primitive':
            return self.open_placed_primitive(editing=feature)
        if feature.kind == 'drawing_annotations':
            from UI.main.drawing_annotation_editor import open_drawing_annotations

            return open_drawing_annotations(self, edit_id=feature.id)
        editor = {'form_plane': self.open_form_plane, 'form_box': self.open_form_box,
                  'form_bridge': self.open_form_bridge, 'bezier_surface': self.open_bezier_surface,
                  'patch_rectangular_bezier_rail': self.open_rail_patch}.get(feature.kind)
        if editor is not None:
            return editor(edit_id=feature.id)
        if feature.kind in ('component_position_set', 'component_rigid_position_set'):
            from UI.main.component_position_set import position_components
            return position_components(self, editing=feature)
        if feature.kind == 'motion_link_scalar_pair':
            return self.open_motion_link(feature.id)
        if feature.kind == 'tangent_slider_relationship':
            return self.open_tangent_relationship(edit_id=feature.id)
        if feature.kind == PARAMETER_PIN_KIND:
            return self.run_browser_command(f'derive_parameters:update:{feature.id}')
        if feature.kind == DERIVE_SKETCH_KIND:
            return self.run_browser_command(f'derive_sketch:update:{feature.id}')
        if feature.kind == DERIVE_KIND:
            return self.run_browser_command(f'derive:update:{feature.id}')
        if feature.kind == 'external_component_reference':
            from UI.main.external_component_commands import external_command
            return external_command(self, feature.parameters['occurrence'], 'position')
        if feature.kind == 'local_component_instance':
            return self.edit_component_pattern_or_position(feature)
        manager = self.action_manager
        if manager.interaction_locked or manager.sketch_editing or manager.pending_sketch or manager.selecting_sketch_plane:
            raise ValueError('Finish or cancel the current tool first.')
        if feature.kind == 'fillet' and {'full_round', 'full_round_sets'}.intersection(feature.parameters):
            from UI.main.full_round_edit import FullRoundEditDialog

            dialog = FullRoundEditDialog(self, feature)
            self.show_scene_operation(dialog, dialog.windowTitle())
            return dialog
        if feature.kind == 'base_feature':
            return self.open_base_feature(editing=feature)
        if feature.kind == 'scale' and 'referenced_scale' in feature.parameters:
            return self.open_referenced_scale(editing=feature)
        if feature.kind == 'move':
            from UI.model.referenced_move import REFERENCED_MOVE
            if REFERENCED_MOVE in feature.parameters:
                from UI.main.referenced_move_edit import ReferencedMoveEditDialog
                dialog = ReferencedMoveEditDialog(self, feature)
                self.show_scene_operation(dialog, dialog.windowTitle())
                return dialog
        if feature.kind == 'move' and 'align_origin' in feature.parameters:
            from UI.main.align_edit_dialog import AlignEditDialog
            dialog = AlignEditDialog(manager, feature, self.window,
                                     translate=getattr(getattr(self, 'shell_language', None), 'text', None))
            self.show_scene_operation(dialog, dialog.windowTitle())
            return dialog
        if (feature.kind in ('construction_mirror', 'material_mirror')
                or feature.parameters.get('method') == 'construction_mirror_instance'):
            saved = manager.parametric_graph.feature_step(feature.input_id) if feature.kind.startswith('datum_') else feature
            return self.open_entity_mirror(editing=saved) if saved is not None else None
        if feature.kind == 'construction_pattern' or feature.parameters.get('method') == 'construction_pattern_instance':
            saved = manager.parametric_graph.feature_step(feature.input_id) if feature.kind != 'construction_pattern' else feature
            return self.open_construction_pattern(editing=saved) if saved is not None else None
        if feature.kind == 'emboss' and 'native_emboss' in feature.parameters:
            return self.open_native_emboss(editing=feature)
        if feature.kind == 'face_pattern':
            return self.open_face_pattern(editing=feature)
        if feature.kind == 'feature_pattern':
            return self.open_feature_pattern(feature=feature)
        if feature.kind == 'split_body':
            if 'split_supports' in feature.parameters:
                return self.open_split_body_mixed(editing=feature)
            return (self.open_split_body_by_planes(editing=feature) if 'split_planes' in feature.parameters
                    else self.edit_split_body(feature.id))
        if feature.kind in ('replace_face', 'delete_face_heal', 'move_planar_faces'):
            return self.open_face_edit(feature.kind, editing=feature)
        if feature.kind == 'boundary_fill':
            return self.open_boundary_fill(editing=feature)
        if feature.kind in ('rib', 'web') and 'reinforcement' in feature.parameters:
            return self.open_reinforcement(feature.kind, editing=feature)
        if feature.kind == 'assembly_pose_preset':
            return self.open_position_presets(feature.id)
        if feature.kind == 'plastic_screw_boss':
            from UI.main.plastic_screw_boss_dialog import open_screw_boss
            return open_screw_boss(self, editing=feature)
        if feature.kind in ('sheet_unfold', 'sheet_unfold_hole'):
            return self.edit_sheet_development(feature)
        if feature.kind == 'sheet_flat_pattern':
            from UI.main.sheet_flat_pattern_dialog import open_flat_pattern
            return open_flat_pattern(self, edit_id=feature.id)
        if feature.kind == 'sheet_edge_flange':
            from UI.main.sheet_edge_flange_dialog import open_sheet_edge_flange
            return open_sheet_edge_flange(self, edit_id=feature.id)
        if feature.kind == 'sheet_corner_relief':
            from UI.main.sheet_corner_relief_dialog import open_sheet_corner_relief
            return open_sheet_corner_relief(self, edit_id=feature.id)
        if feature.kind == 'sheet_line_bend':
            from UI.main.sheet_line_bend_dialog import open_sheet_line_bend
            return open_sheet_line_bend(self, edit_id=feature.id)
        if feature.kind == 'sheet_parallel_bends':
            from UI.main.sheet_parallel_bend_dialog import open_parallel_bend
            return open_parallel_bend(self, edit_id=feature.id)
        if feature.kind == 'sheet_opposite_returns':
            from UI.main.sheet_opposite_returns_dialog import open_opposite_returns
            return open_opposite_returns(self, edit_id=feature.id)
        if feature.kind == 'sheet_base_flange':
            from UI.main.sheet_base_flange_dialog import open_sheet_base_flange
            return open_sheet_base_flange(self, edit_id=feature.id)
        if feature.kind in PATH_PATTERN_KINDS:
            return self.open_path_pattern(editing=feature)
        if feature.kind in ('rectangular_pattern', 'circular_pattern') and 'body_pattern_options' in feature.parameters:
            return self.open_body_pattern(feature.kind.removesuffix('_pattern'), editing=feature)
        if feature.kind == 'ball_joint_center':
            from UI.main.rigid_joint_dialog import edit_ball_joint
            return edit_ball_joint(self, feature.id)
        if feature.kind == 'planar_joint_face':
            from UI.main.rigid_joint_dialog import edit_planar_joint
            return edit_planar_joint(self, feature.id)
        if feature.kind == 'pin_slot_joint_orthogonal':
            from UI.main.rigid_joint_dialog import edit_pin_slot_joint
            return edit_pin_slot_joint(self, feature.id)
        if feature.kind == 'cylindrical_joint_axis':
            from UI.main.rigid_joint_dialog import edit_cylindrical_joint
            return edit_cylindrical_joint(self, feature.id)
        if feature.kind == 'slider_joint_axis':
            from UI.main.rigid_joint_dialog import edit_slider_joint
            return edit_slider_joint(self, feature.id)
        if feature.kind == 'revolute_joint_circle':
            from UI.main.rigid_joint_dialog import edit_revolute_joint
            return edit_revolute_joint(self, feature.id)
        if feature.kind == 'rigid_joint_aligned':
            from UI.main.rigid_joint_dialog import edit_rigid_joint
            return edit_rigid_joint(self, feature.id)
        if feature.kind == TOLERANT_OPEN_SHELL_KIND:
            return self.open_tolerant_stitch(edit_id=feature.id)
        if feature.kind == CLOSED_STITCH_KIND:
            return self.open_closed_stitch(edit_id=feature.id)
        if feature.kind == TWO_POINT_PATCH_KIND:
            return self.open_two_point_patch(edit_id=feature.id)
        if feature.kind == POINT_PATCH_KIND:
            return self.open_point_patch(edit_id=feature.id)
        if feature.kind == OPEN_SHELL_STITCH_KIND:
            return self.open_shell_stitch(edit_id=feature.id)
        if feature.kind == PLANAR_STITCH_KIND:
            return self.open_planar_stitch(edit_id=feature.id)
        if feature.kind == EXTEND_OPPOSITE_SURFACE_KIND:
            return self.open_extend_opposite(edit_id=feature.id)
        if feature.kind in (CYLINDER_EXTEND_KIND, CONE_EXTEND_KIND, SPHERE_EXTEND_KIND):
            return self.open_extend_cylinder(edit_id=feature.id)
        if feature.kind == 'local_component_mirror':
            return self.open_mirror_component(edit_id=feature.id)
        if feature.kind == EXTEND_SURFACE_KIND:
            return self.open_extend_surface(edit_id=feature.id)
        if feature.kind in (SPLIT_PROJECTED_SPLINE_KIND, SPLIT_PROJECTED_SPLINE_INNER):
            return self.open_projected_spline_split(edit_id=feature.id)
        if feature.kind == SOLID_TRIM_SURFACE_KIND:
            return self.open_solid_surface_trim(edit_id=feature.id)
        if feature.kind in (TRIM_SURFACE_KIND, TRIM_POLYNOMIAL_POLYGON_KIND, CONIC_SPLINE_TRIM_KIND, CONCAVE_SPLINE_TRIM_KIND):
            return self.open_trim_surface(edit_id=feature.id)
        if feature.kind == 'surface_body_mirror':
            from UI.main.surface_body_mirror_dialog import open_surface_body_mirror
            return open_surface_body_mirror(self, edit_id=feature.id)
        if feature.kind == BOUNDARY_PATCH_KIND:
            return self.open_boundary_patch(edit_id=feature.id)
        if feature.kind == 'ruled_surface_loft':
            return self.open_ruled_surface_loft(edit_id=feature.id)
        if feature.kind == LOFT_SURFACE_KIND:
            return self.open_loft_surface(edit_id=feature.id)
        if feature.kind == 'linear_solid_sweep':
            return self.open_linear_solid_sweep(editing=feature)
        if feature.kind == SWEEP_ARC_SURFACE_KIND:
            return self.open_arc_sweep_surface(edit_id=feature.id)
        if feature.kind == SWEEP_SURFACE_KIND:
            return self.open_sweep_surface(edit_id=feature.id)
        if feature.kind == REVOLVE_SURFACE_KIND:
            return self.open_revolve_surface(edit_id=feature.id)
        if feature.kind == EXTRUDE_SURFACE_KIND:
            return self.open_extrude_surface(edit_id=feature.id)
        if feature.kind == 'offset_axial_surface_shell':
            from UI.main.axial_surface_range import open_axial_surface_offset

            return open_axial_surface_offset(self, edit_id=feature.id)
        if feature.kind == 'extend_axial_surface_shell':
            from UI.main.axial_surface_range import open_axial_surface_range

            return open_axial_surface_range(self, edit_id=feature.id)
        if feature.kind == 'thicken_axial_surface_shell':
            from UI.main.axial_surface_wall import open_axial_surface_wall

            return open_axial_surface_wall(self, edit_id=feature.id)
        if feature.kind == SPHERE_OFFSET_KIND:
            return self.open_spherical_offset(edit_id=feature.id)
        if feature.kind == TORUS_OFFSET_KIND:
            return self.open_toroidal_offset(edit_id=feature.id)
        if feature.kind == TORUS_SECTOR_KIND:
            return self.open_toroidal_sector(edit_id=feature.id)
        if feature.kind == TORUS_EXTEND_KIND:
            return self.open_toroidal_extension(edit_id=feature.id)
        if feature.kind == CONE_OFFSET_KIND:
            return self.open_conical_offset(edit_id=feature.id)
        if feature.kind == CYLINDER_OFFSET_KIND:
            return self.open_cylindrical_offset(edit_id=feature.id)
        if feature.kind in (SURFACE_KIND, 'offset_freeform_surface', POLYGON_SPLINE_OFFSET_KIND):
            return self.open_offset_surface(edit_id=feature.id)
        if feature.kind == 'datum_plane':
            from UI.model.surface_construction_axis import SURFACE_ANGLE_PLANE, SURFACE_TANGENT_PLANE

            if feature.parameters.get('method') in ('tangent', 'native_tangent_plane', SURFACE_TANGENT_PLANE):
                return self.create_tangent_plane(manager.parametric_graph, editing=feature)
            if feature.parameters.get('method') in ('angle', 'native_angle_plane', SURFACE_ANGLE_PLANE):
                return self.open_plane_at_angle(editing=feature)
        if feature.kind == 'datum_plane' and feature.parameters.get('method') == 'user_coordinate_system':
            return self.open_user_coordinate_system(editing=feature)
        if feature.kind == 'datum_plane':
            from UI.model.surface_construction_axis import SURFACE_OFFSET_METHODS

            if feature.parameters.get('method') in ('offset', 'offset_to_object', *SURFACE_OFFSET_METHODS):
                return self.open_offset_plane(editing=feature)
        if feature.kind == 'datum_plane' and feature.parameters.get('method') in ('plane_along_path','plane_along_closed_conic','plane_along_closed_spline','plane_along_closed_fit_loop','plane_along_closed_sketch_chain','plane_along_closed_solid_chain'):
            return self.open_plane_along_path(editing=feature)
        if feature.kind == 'datum_point' and feature.parameters.get('method') in (
                'point_extended_straight_edges', 'point_extended_line_finite_conic'):
            return self.open_extended_line_point(editing=feature)
        if feature.kind == 'datum_point':
            from UI.main.finite_edge_point_dialog import FiniteEdgePointDialog
            from UI.model.finite_edge_point import FINITE_EDGE_POINT_METHODS

            if feature.parameters.get('method') in FINITE_EDGE_POINT_METHODS:
                return self.run_construction_panel(FiniteEdgePointDialog, editing=feature)
            from UI.model.surface_center_point import SURFACE_CENTER_POINT

            if feature.parameters.get('method') == SURFACE_CENTER_POINT:
                return self.open_surface_center(editing=feature)
            if feature.parameters.get('method') in ('point_center', 'point_finite_conic_center', 'point_finite_conic_face_center'):
                return self.open_point_center(editing=feature)
        if feature.kind == 'datum_point' and feature.parameters.get('method') == 'point_extended_arc_finite_line':
            return self.open_extended_arc_point(editing=feature)
        if feature.kind == 'datum_point' and feature.parameters.get('method') in ('point_along_path','point_along_closed_conic','point_along_closed_spline','point_along_closed_fit_loop','point_along_closed_sketch_chain','point_along_closed_solid_chain'):
            return self.open_point_along_path(editing=feature)
        if feature.kind in (THICKEN_KIND, ROUND_THICKEN_KIND, TORUS_THICKEN_KIND, 'thicken_freeform_surface', 'thicken_polygonal_native_spline', *CYLINDRICAL_THICKEN_KINDS):
            return self.open_thicken_surface(edit_id=feature.id)
        if DraftDialog.can_edit(manager.parametric_graph, feature):
            self.show_scene_operation(DraftDialog(manager, self.model_browser, self.window, editing=feature,
                                                  translate=getattr(getattr(self, 'shell_language', None), 'text', str)), 'Edit Draft')
        elif ShellDialog.can_edit(manager.parametric_graph, feature):
            self.show_scene_operation(ShellDialog(manager, self.model_browser, self.window, editing=feature,
                                                  translate=getattr(getattr(self, 'shell_language', None), 'text', str)), 'Edit Shell')
        elif feature.kind == 'press_pull' and 'offset_face_sets' in feature.parameters:
            return self.open_offset_face_sets(editing=feature)
        elif SolidDetailDialog.can_edit_on_body(manager.parametric_graph, feature, 'press_pull'):
            self.show_scene_operation(SolidDetailDialog(manager, 'press_pull', self.window, editing=feature),
                                      'Edit Offset Face')
        else:
            self.show_scene_operation(FeatureEditor(self, feature), 'Edit Feature')

    def open_reference_repair(self, feature):
        self.show_scene_operation(ReferenceRepairDialog(self.action_manager, feature, self.window), 'Reselect Geometry')

    def reorder_timeline(self, original, target):
        manager = self.action_manager
        graph = manager.parametric_graph
        if (graph is None or manager.interaction_locked or manager.sketch_editing or self.timeline_preview is not None
                or self.timeline_component_filter_active()):
            return
        feature = graph.features[original - 1]
        candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
        try:
            candidate.reorder(feature.id, target - 1)
            manager.install_parametric_graph(candidate, allow_empty=True)
            self.timeline_widget.setCurrentRow(target)
        except ValueError as exc:
            if not self.offer_reference_repair(exc):
                self.report_status(str(exc))

    def reorder_timeline_range(self, first, last, boundary):
        manager = self.action_manager
        graph = manager.parametric_graph
        if (graph is None or not self._direct_model_allowed() or self.timeline_component_filter_active()
                or not 1 <= first <= last <= self.timeline_widget.count() - 1):
            return False
        try:
            candidate = graph.reordered_range(first - 1, last - 1, boundary - 1)
            if candidate is graph:
                return False
            manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True)
            count = last - first + 1
            landing = boundary - count if boundary > last else boundary
            with QtCore.QSignalBlocker(self.timeline_widget):
                self.timeline_widget.clearSelection()
                self.timeline_widget.setCurrentRow(landing, QtCore.QItemSelectionModel.NoUpdate)
                for row in range(landing, landing + count):
                    item = self.timeline_widget.item(row)
                    if item is not None and not item.isHidden():
                        item.setSelected(True)
            self.timeline_widget.scrollToItem(self.timeline_widget.item(landing))
            self.update_timeline_controls()
            return True
        except ValueError as exc:
            self.report_status(str(exc))
            return False

    def timeline_component_records(self, graph):
        from UI.model.component_graph import ComponentCreation, component_projection

        if getattr(self, '_timeline_scope_graph', None) is not graph or not hasattr(self, '_timeline_features'):
            self._timeline_scope_graph = graph
            self._timeline_features = graph.features if graph is not None else ()
            self._timeline_component_names = None
            self._timeline_component_index = None
        if getattr(self, '_timeline_component_names', None) is None:
            results = graph.results if graph is not None else {}
            self._timeline_component_names = {
                creation.occurrence.identity: creation.definition.name for creation in results.values()
                if isinstance(creation, ComponentCreation)}
            self._timeline_component_names.update(
                (record.occurrence.identity, record.definition.name) for record in component_projection(graph)[0].values())
        return self._timeline_component_names

    def timeline_component_scope(self, graph):
        from UI.model.timeline_component_scope import timeline_components

        self.timeline_component_records(graph)
        if self._timeline_component_index is None:
            self._timeline_component_index = timeline_components(graph, self._timeline_features)
        return self._timeline_component_index

    def timeline_component_filter_active(self):
        toggle = getattr(self, 'timeline_filter_action', None)
        if toggle is None or not toggle.isChecked():
            return False
        manager = self.action_manager
        _, graph = document_model(manager)
        return getattr(manager, 'active_component_occurrence', None) in self.timeline_component_records(graph)

    def change_timeline_component_display(self):
        self._timeline_revealed = None
        self.apply_timeline_groups()
        self.update_timeline_controls()
        settings = getattr(self, 'settings', None)
        if settings is not None:
            settings.setValue('timeline/hide_inactive_components', self.timeline_filter_action.isChecked())
            settings.setValue('timeline/component_swatches', self.timeline_swatches_action.isChecked())

    def apply_timeline_groups(self):
        from UI.main.timeline_presentation import apply_timeline_view
        from UI.model.timeline_component_scope import TimelineComponents

        manager = self.action_manager
        marker = getattr(manager, 'marker_edit', None)
        graph = marker.graph if marker else manager.parametric_graph
        names = self.timeline_component_records(graph)
        filter_enabled = self.timeline_component_filter_active()
        if (option := getattr(self, 'timeline_filter_action', None)) is not None:
            option.setEnabled(bool(names))
        swatches = bool((option := getattr(self, 'timeline_swatches_action', None)) is not None and option.isChecked())
        if option is not None:
            option.setEnabled(bool(names))
        scope = self.timeline_component_scope(graph) if filter_enabled or swatches else TimelineComponents({}, names, {})
        if (browser := getattr(self, 'model_browser', None)) is not None and hasattr(browser, 'set_component_swatches'):
            browser.set_component_swatches(swatches)
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda text: text)
        apply_timeline_view(self.timeline_widget, self._timeline_features, getattr(self, 'timeline_groups', ()),
                            scope, active=getattr(manager, 'active_component_occurrence', None),
                            filter_inactive=filter_enabled, swatches=swatches,
                            revealed=getattr(self, '_timeline_revealed', None), translate=translate)
        if not self.timeline_widget.signalsBlocked():
            self.refresh_timeline_geometry()

    def collapsed_timeline_group_menu(self, row, position):
        timeline = self.timeline_widget
        feature_id = timeline.item(row).data(QtCore.Qt.UserRole)
        group = next((group for group in self.timeline_groups if feature_id in group['features']), None)
        if group is None:
            return
        graph = self.action_manager.parametric_graph
        document = self.timeline_group_document()
        ids = set(group['features'])
        menu = QtWidgets.QMenu(timeline)
        menu.addAction('Expand Group', lambda: self.change_timeline_group_visibility(group, graph, document))
        if self.timeline_preview is None:
            self.add_timeline_group_edit_menu(menu,group)
            menu.addAction('Rename Group…', lambda: self.rename_timeline_group(group, context=(graph, document)))
            menu.addAction('Ungroup', lambda: self.expand_timeline_group(group, graph, document))
        menu.addSeparator()
        boundary = timeline.group_boundary(row)
        mark = menu.addAction('Roll History Marker Here')
        suppression = {}
        if self.timeline_preview is None and graph is not None:
            states = {feature.suppressed for feature in graph.features if feature.id in ids}
            for suppressed in sorted(states):
                action = menu.addAction('Unsuppress Group' if suppressed else 'Suppress Group')
                action.setObjectName('timelineUnsuppress' if suppressed else 'timelineSuppress')
                suppression[action] = not suppressed
        chosen = self.execute_timeline_menu(menu, position)
        if self.timeline_group_context_matches(graph, document, group, allow_preview=True):
            if chosen == mark:
                self.move_history_marker(boundary)
            elif chosen in suppression and self.timeline_preview is None:
                self.apply_timeline_suppression(graph, ids, suppression[chosen])
        menu.deleteLater()

    def timeline_group_selection(self, feature_id):
        timeline = self.timeline_widget
        rows = sorted(timeline.row(item) for item in timeline.selectedItems() if not item.isHidden())
        if len(rows) < 2 or rows[0] < 1 or rows[-1] - rows[0] + 1 != len(rows):
            return []
        ids = [timeline.item(row).data(QtCore.Qt.UserRole) for row in rows]
        existing = {key for group in getattr(self, 'timeline_groups', ()) for key in group['features']}
        return ids if feature_id in ids and not existing.intersection(ids) else []

    def timeline_group_document(self):
        return getattr(getattr(self, 'documents', None), 'current', None)

    def timeline_group_context_matches(self, graph, document, group=None, *, allow_preview=False):
        return (self.action_manager.parametric_graph is graph
                and self.timeline_group_document() is document
                and (allow_preview or self.timeline_preview is None)
                and (group is None or any(item is group for item in self.timeline_groups)))

    def create_timeline_group(self, feature_id, *, context=None):
        graph, document = context or (self.action_manager.parametric_graph, self.timeline_group_document())
        if not self.timeline_group_context_matches(graph, document):
            return False
        if len(self.timeline_groups) >= 100:
            self.report_status('A document can contain up to 100 timeline groups.')
            return
        ids = self.timeline_group_selection(feature_id)
        if not ids:
            return
        name, accepted = self.panel_inputs.getText(self.window, 'New Timeline Group', 'Group name')
        if (not accepted or not 1 <= len(name.strip()) <= 80
                or not self.timeline_group_context_matches(graph, document)
                or len(self.timeline_groups) >= 100 or self.timeline_group_selection(feature_id) != ids):
            return False
        self.timeline_groups.append({'name': name.strip(), 'features': ids, 'collapsed': False})
        self.apply_timeline_groups()
        return True

    def toggle_timeline_group_at(self, row):
        item = self.timeline_widget.item(row)
        if item is not None and item.data(GROUP_ROLE):
            feature_id = item.data(QtCore.Qt.UserRole)
            group = next((group for group in self.timeline_groups if feature_id in group['features']), None)
            if group is not None:
                self.toggle_timeline_group(group)

    def toggle_timeline_group(self, group):
        group['collapsed'] = not group['collapsed']
        self.apply_timeline_groups()

    def change_timeline_group_visibility(self, group, graph, document):
        if not self.timeline_group_context_matches(graph, document, group, allow_preview=True):
            return False
        self.toggle_timeline_group(group)
        return True

    def rename_timeline_group(self, group, *, context=None):
        graph, document = context or (self.action_manager.parametric_graph, self.timeline_group_document())
        if not self.timeline_group_context_matches(graph, document, group):
            return False
        before = group['name']
        name, accepted = self.panel_inputs.getText(self.window, 'Rename Timeline Group', 'Group name', text=before)
        if (not accepted or not 1 <= len(name.strip()) <= 80 or name.strip() == before
                or not self.timeline_group_context_matches(graph, document, group) or group['name'] != before):
            return False
        group['name'] = name.strip()
        self.apply_timeline_groups()
        return True

    def add_timeline_group_edit_menu(self,menu,group):
        text=getattr(getattr(self,'shell_language',None),'text',str)
        edit=QtWidgets.QMenu(text('Edit Group'),menu)
        menu.addMenu(edit)
        menu._timeline_group_edit_menu=edit
        action=edit.addAction(text('Expand'))
        edit._timeline_expand_group_action=action
        action.setObjectName('timelineExpandGroupWrapper')
        action.setToolTip(text('Remove the group wrapper and keep all its operations.'))
        graph=self.action_manager.parametric_graph
        document = self.timeline_group_document()
        action.triggered.connect(lambda _checked=False:self.expand_timeline_group(group,graph,document))
        return action

    def expand_timeline_group(self,group,graph,document):
        # The Edit Group command is distinct from the ribbon toggle,
        # which merely shows/hides members. A stale context menu must
        # never remove a wrapper from a different document.
        if not self.timeline_group_context_matches(graph, document, group):
            return False
        return self.remove_timeline_group(group)

    def remove_timeline_group(self, group):
        if self.timeline_preview is not None:
            return False
        index=next((i for i,item in enumerate(self.timeline_groups) if item is group),None)
        if index is None:
            return False
        del self.timeline_groups[index]
        self.apply_timeline_groups()
        return True

    def edit_loft(self, feature_id):
        manager = self.action_manager
        if manager.interaction_locked or manager.sketch_editing or manager.pending_sketch or manager.selecting_sketch_plane:
            raise ValueError('Finish or cancel the active scene operation first.')
        translate = getattr(getattr(self, 'shell_language', None), 'text', None)
        dialog = LoftDialog(manager, self.window, feature_id=feature_id, translate=translate,
                            hidden_body_ids=self.hidden_extrude_body_ids() or ())
        self.show_scene_operation(dialog, dialog.windowTitle())

    def edit_split_body(self, feature_id):
        manager = self.action_manager
        if not self._direct_model_allowed() or manager.parametric_graph is None:
            return None
        feature = manager.parametric_graph.feature_step(feature_id)
        if feature is None or not SplitBodyDialog.can_edit(manager.parametric_graph, feature):
            return None
        translate = getattr(getattr(self, 'shell_language', None), 'text', None)
        dialog = SplitBodyDialog(manager, self.window, editing=feature, translate=translate)
        self.show_scene_operation(dialog, dialog.windowTitle())
        return dialog

    def edit_split_face(self, feature_id):
        manager = self.action_manager
        if manager.interaction_locked or manager.sketch_editing or manager.pending_sketch or manager.selecting_sketch_plane:
            raise ValueError('Finish or cancel the active scene operation first.')
        translate = getattr(getattr(self, 'shell_language', None), 'text', None)
        self.show_scene_operation(SplitFaceDialog(manager, self.window, feature_id=feature_id, translate=translate), 'Edit Split Face')

    def edit_thread(self, feature_id):
        manager = self.action_manager
        if manager.interaction_locked or manager.sketch_editing or manager.pending_sketch or manager.selecting_sketch_plane:
            raise ValueError('Finish or cancel the active scene operation first.')
        feature = next((item for item in manager.parametric_graph.features if item.id == feature_id), None)
        if feature is None:
            raise ValueError('Choose an active Thread operation in the timeline.')
        self.show_scene_operation(SolidDetailDialog(manager, 'thread', self.window, editing=feature), 'Edit Thread')

    def reselect_feature_profile(self, feature_id):
        manager = self.action_manager
        graph = manager.parametric_graph
        feature = next((item for item in graph.features if item.id == feature_id), None)
        if feature is None or feature.kind not in ('extrude', 'revolve', 'sweep') or not feature.input_id:
            raise ValueError('Choose a feature with a sketch dependency.')
        if feature.kind == 'extrude' and (feature.parameters.get('curves') or any(
                'sketch_id' in record for record in feature.parameters.get('profiles', ()))):
            self.edit_profile_operation(feature)
            return
        sketch_id = feature.input_id
        profiles = manager.show_parametric_profiles(sketch_id)
        if not profiles: raise ValueError('The sketch has no closed profiles.')
        manager.show_profile_selection_geometry(sketch_id, 'reselect')
        def selected(index):
            try:
                current = manager.parametric_graph
                operation = next(item for item in current.features if item.id == feature_id)
                sketch = current.results[sketch_id]
                indices = (index,) if isinstance(index, int) else index
                if any(not 0 <= item < len(sketch.profiles) for item in indices):
                    raise ValueError('Profile is no longer available.')
                selections = [ActionManager.profile_selection_parameters(sketch, item) for item in indices]
                params = dict(operation.parameters)
                for name in ('profiles', 'profile_index', 'profile_count', 'profile_key', 'profile_witness'):
                    params.pop(name, None)
                if len(selections) == 1:
                    params.update(selections[0])
                else:
                    params['profiles'] = selections
                candidate = FeatureGraph.from_data(current.to_data())
                candidate.edit(feature_id, parameters=params)
                manager.install_parametric_graph(candidate, allow_empty=True)
                if manager.current_part is None: manager.show_parametric_profiles(sketch_id)
                manager.status_callback('Sketch profile updated.' + (' Unsuppress the operation to rebuild it.' if operation.suppressed else ''))
            except Exception as exc:
                QtWidgets.QMessageBox.warning(self.window, 'Sketch profile', str(exc))
        if 'profiles' in feature.parameters:
            manager.request_profile_selection(selected, multiple=True)
        else:
            manager.request_profile_selection(selected)

    def edit_graph_parameters(self):
        manager = self.action_manager
        if manager.sketch_editing or manager.pending_sketch or manager.selecting_sketch_plane:
            manager.status_callback('Finish or cancel the current sketch before editing model parameters.')
            return
        graph = manager.parametric_graph
        if graph is None:
            QtWidgets.QMessageBox.information(self.window, 'Parameters', 'Open or create a parametric model first.')
            return
        from UI.main.parameter_table import ParametersDialog
        dialog = ParametersDialog(self, graph)
        if dialog.exec() != QtWidgets.QDialog.Accepted:
            return
        try:
            candidate = dialog.model_candidate or FeatureGraph(graph.features, dialog.parameters, previous=graph)
            if candidate.to_data() != graph.to_data():
                browser = getattr(self, 'model_browser', None)
                legacy = styles = ()
                # Editing only parameter annotations leaves the model intact.
                if browser is not None and dict(candidate.parameters) != dict(graph.parameters):
                    legacy = styles = browser.body_appearance_snapshot()
                    if legacy:
                        from UI.model.legacy_appearance_rebuild import preserve_legacy_appearance_on_parameter_edit
                        try:
                            styles = preserve_legacy_appearance_on_parameter_edit(legacy, graph, candidate)
                        except (ValueError, RuntimeError):
                            # An optional legacy witness must not block a valid rebuild.
                            pass
                manager.install_parametric_graph(candidate, preserve_camera=True)
                if styles != legacy:
                    browser.set_body_appearances(styles)
        except Exception as exc:
            if not self.offer_reference_repair(exc):
                QtWidgets.QMessageBox.warning(self.window, 'Parametric rebuild', str(exc))

    def offer_reference_repair(self, error, *, finish_sketch=False):
        if not isinstance(error, RebuildError):
            return False
        if (plan := prepare_thin_chain_review(error, self.action_manager.parametric_graph)) is not None:
            language = getattr(getattr(self, 'shell_language', None), 'text', None)
            dialog = ThinChainReviewDialog(self.action_manager, plan, self.window,
                                           finish_sketch=finish_sketch, translate=language)
            self.show_scene_operation(dialog, 'Review Thin Extrude chains')
            return True
        context = error.repair_prefix()
        if context is None or next(failed_selections(*context), None) is None:
            return False
        prefix, feature = context
        dialog = ReferenceRepairDialog(self.action_manager, feature, self.window, source_graph=prefix,
                                       pending=error.proposed, finish_sketch=finish_sketch)
        self.show_scene_operation(dialog, 'Reselect Geometry')
        return True

    def new_parametric_model(self):
        manager = self.action_manager
        if manager.pending_sketch or manager.sketch_editing or manager.selecting_sketch_plane:
            QtWidgets.QMessageBox.information(self.window, 'Parametric model', 'Finish the current sketch first.')
            return
        if manager.current_part is not None or manager.parametric_graph is not None:
            answer = QtWidgets.QMessageBox.question(self.window, 'Parametric model',
                'Replace the current model and its history with a new parametric model?')
            if answer != QtWidgets.QMessageBox.Yes:
                return
        try:
            self.recovery.capture()
            plane = Feature.create('Plane', 'datum_plane', {'origin': [0, 0, 0], 'normal': [0, 0, 1]})
            sketch = Feature.create('Rectangle', 'rectangle_sketch', {'width': 'width', 'height': 'height'}, plane.id)
            extrude = Feature.create('Extrude', 'extrude', {'distance': 'depth'}, sketch.id)
            previous = manager.parametric_graph
            graph = FeatureGraph([plane, sketch, extrude], {'width': '10', 'height': '10', 'depth': '10'},
                                 design_intent=previous.design_intent if previous is not None else None)
            self.model_browser.reset_visibility()
            manager.install_parametric_graph(graph, reset_history=True)
            self.set_document_path(None)
            self.recovery.new_document()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self.window, 'Parametric model', str(exc))

    def show_timeline_dependencies(self, graph, feature_id, *, blockers=()):
        if self.action_manager.parametric_graph is not graph:
            return False
        report = describe_timeline_dependencies(graph, feature_id)
        language = getattr(getattr(self, 'shell_language', None), 'text', None)
        dialog = TimelineDependenciesDialog(report, self.window, blockers=blockers, translate=language)
        dialog.feature_requested.connect(self.reveal_timeline_feature)
        dialog.exec()
        return True

    def find_timeline_feature(self):
        graph = self.action_manager.parametric_graph
        if graph is None or self.action_manager.interaction_locked:
            return False
        language = getattr(getattr(self, 'shell_language', None), 'text', None)
        scope = self.timeline_component_scope(graph)
        widget = self.timeline_widget
        filtered = {item.data(QtCore.Qt.UserRole) for row in range(1, widget.count())
                    if (item := widget.item(row)).data(FILTER_HIDDEN_ROLE)}
        dialog = TimelineFindDialog(timeline_search_rows(graph, scope, filtered), self.window, translate=language)
        if dialog.exec() != QtWidgets.QDialog.Accepted or graph is not self.action_manager.parametric_graph:
            return False
        return self.reveal_timeline_feature(dialog.feature_id)

    def show_timeline_compute_time(self):
        graph = self.action_manager.parametric_graph
        if graph is None or not self._direct_model_allowed():
            self.report_status('Finish the active operation and open a parametric timeline before profiling.')
            return False
        QtWidgets.QApplication.setOverrideCursor(QtGui.QCursor(QtCore.Qt.WaitCursor))
        try:
            report = profile_timeline(graph)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        language = getattr(getattr(self, 'shell_language', None), 'text', None)
        dialog = TimelineTimingDialog(report, self.window, translate=language, owner=self)
        dialog.feature_requested.connect(self.reveal_timeline_feature)
        dialog.exec()
        return True

    def reveal_timeline_feature(self, feature_id):
        widget = self.timeline_widget
        for row in range(1, widget.count()):
            item = widget.item(row)
            if item.data(QtCore.Qt.UserRole) != feature_id:
                continue
            if item.data(FILTER_HIDDEN_ROLE):
                self._timeline_revealed = feature_id
                self.apply_timeline_groups()
            if item.isHidden():
                group = next((entry for entry in getattr(self, 'timeline_groups', ())
                              if feature_id in entry['features']), None)
                if group is not None and group['collapsed']:
                    self.toggle_timeline_group(group)
            with QtCore.QSignalBlocker(widget):
                widget.setCurrentItem(item)
            widget.scrollToItem(item, QtWidgets.QAbstractItemView.PositionAtCenter)
            self.update_timeline_controls()
            return True
        return False

    def compute_all(self):
        manager = self.action_manager
        if (manager.sketch_editing or manager.pending_sketch or manager.selecting_sketch_plane
                or manager.interaction_locked or manager.profile_selection_callback is not None
                or self.timeline_preview is not None or self.panel_inputs.active_dialog is not None):
            self.report_status('Finish or cancel the current operation before computing history.')
            return False
        _, graph = document_model(manager)
        if graph is None:
            self.report_status('Compute All is available only in parametric models.')
            return False

        before = self.document_fingerprint()
        visibility = self.model_browser.export_visibility()
        try:
            # No previous graph: force every step to rebuild rather than reuse cached results.
            candidate = FeatureGraph.from_data(graph.to_data())
            self.compute_failure = (None, None, '')
            manager.install_parametric_graph(candidate, record=False, allow_empty=True,
                                             preserve_camera=True)
        except (ValueError, RuntimeError) as exc:
            self.compute_failure = (graph, getattr(exc, 'feature_id', None), str(exc))
            self.refresh_timeline()
            self.report_status(f'Compute All failed: {exc}')
            return False

        # The installer restores construction geometry and the Browser reapplies hidden
        # bodies by their stable IDs. Restore visible sketch profiles as well.
        for feature_id in visibility.get('visible_sketches', [visibility['visible_sketch']]):
            if feature_id in manager.parametric_graph.results:
                manager.show_browser_sketch(feature_id)
        self.model_browser.refresh(manager)

        # A rebuild replaces the cached graph and solid objects, not the document.
        # Move the saved and recovery identities only if they referred to this version.
        after = self.document_fingerprint()
        for owner, attribute in ((self.documents.current, 'baseline'), (self.recovery, 'last')):
            saved = getattr(owner, attribute)
            if saved is not None and saved[0] is before[0] and saved[1] is graph:
                setattr(owner, attribute, after[:2] + saved[2:])

        inactive = {feature.id for feature in candidate.features if feature.suppressed}
        issues = (set(candidate.blocked) - inactive) | set(candidate.link_issues)
        self.report_status(f'Compute All finished with {len(issues)} step(s) needing attention.'
                           if issues else 'Compute All finished.')
        return True

    def document_fingerprint(self):
        manager = self.action_manager
        if manager.interaction_locked or manager.selecting_sketch_plane or manager.pending_sketch and not manager.sketch_editing:
            return None
        draft = None
        if manager.sketch_editing:
            from UI.model.sketch_capture import capture_sketch
            definition = capture_sketch(manager.get_current_sketch_data(), manager.active_center,
                                        manager.u_axis, manager.v_axis)
            draft = (manager.history_edit_graph, manager.history_edit_id, tuple(manager.active_center),
                     tuple(manager.active_normal), tuple(manager.u_axis), json.dumps(definition, sort_keys=True))
        meshes = self.document_meshes()
        image = getattr(getattr(self, 'canvas_images', None), 'image', None)
        if draft is None and manager.current_part is None and manager.parametric_graph is None and not meshes and image is None:
            return None
        view = self.view_controls.snapshot() if hasattr(self, 'view_controls') else {}
        view.pop('camera', None)
        view.pop('expanded', None)
        if 'viewports' in view:
            view['viewports'] = {key: value for key, value in view['viewports'].items()
                                 if key in ('layout', 'synchronized', 'styles', 'hybrid')}
        return (*document_model(manager), len(manager.undo_stack), len(manager.redo_stack),
                len(manager.graph_undo), len(manager.graph_redo),
                manager.document_units, draft,
                json.dumps(manager.construction_planes, sort_keys=True),
                json.dumps(self.model_browser.export_visibility(), sort_keys=True),
                json.dumps(view, sort_keys=True), meshes, image)

    @staticmethod
    def document_state_from_snapshot(data):
        current, undo, redo, planes, timeline, graph, history, visibility, units, draft, view, *embedded = data
        if graph is not None and (undo or redo):
            raise ValueError('This parametric file contains incompatible legacy history.')
        return dict(current=current, undo=undo, redo=redo, planes=planes, timeline=timeline, graph=graph,
                    history=history, visibility=visibility, units=units, draft=draft, view=view,
                    meshes=embedded[0] if embedded else (), canvas_image=embedded[1] if len(embedded) > 1 else None)

    def capture_document_state(self):
        manager = self.action_manager
        current, graph = document_model(manager)
        draft = manager.recoverable_sketch()
        if draft is not None:
            from UI.model.snapshot import validate_sketch_draft
            draft = validate_sketch_draft(draft, previous=manager.parametric_graph)
        mesh_scene = getattr(self, 'mesh_scene', None)
        return dict(current=current, graph=graph, undo=manager.undo_stack.copy(),
                    redo=manager.redo_stack.copy(), planes=[dict(plane) for plane in manager.construction_planes],
                    timeline={'entries': manager.timeline.entries.copy(), 'cursor': manager.timeline.cursor},
                    history={'undo': manager.graph_undo.copy(), 'redo': manager.graph_redo.copy()},
                    visibility=self.model_browser.export_visibility(), units=manager.document_units, draft=draft,
                    view=self.view_controls.snapshot(), recovery=(self.recovery.path, self.recovery.last),
                    legacy_sketches=manager.sketchs_data.copy(), legacy_migration=manager.legacy_migration_redo,
                    meshes=self.document_meshes(), mesh_history=mesh_scene.history.snapshot() if mesh_scene is not None else None,
                    canvas_image=getattr(getattr(self, 'canvas_images', None), 'image', None),
                    component_color_cycling=getattr(self.model_browser, 'component_color_cycling', False),
                    active_component_occurrence=getattr(manager, 'active_component_occurrence', None))

    def restore_document_state(self, state, path):
        if (gesture := getattr(self, 'scene_selection', None)) is not None:
            gesture.cancel(render=False)
        self._component_clipboard = None
        operation = getattr(self, 'active_operation_dialog', None)
        if isinstance(operation, (AppearanceDialog, MeasureDialog, SectionDialog, InterferenceDialog, MassDialog, SurfaceDialog, IsocurveDialog)):
            operation.reject()
        if (canvases := getattr(self, 'canvas_images', None)) is not None:
            canvases.restore(None, render=False)
        if (sections := getattr(self, 'section_analysis', None)) is not None:
            sections.restore(None)
        if (mass := getattr(self, 'mass_analysis', None)) is not None:
            mass.restore(None)
        if (surface := getattr(self, 'surface_analysis', None)) is not None:
            surface.restore(None)
        manager = self.action_manager
        manager.active_component_occurrence = None
        fresh = path is None and (state is None or state.get('new_design') is True)
        state = state or {}
        view = state.get('view') or {}
        mode = (getattr(self, 'preferences', {}).get('modeling_orientation', DEFAULT_MODELING_ORIENTATION)
                if fresh else view.get('modeling_orientation', DEFAULT_MODELING_ORIENTATION))
        self.set_document_orientation(mode)
        self.set_document_cube_front(view.get('cube_front', 0))
        self._insert_sketch_return = None
        self.history_preview_action.setChecked(False)
        manager.marker_edit = None
        self.set_navigation_mode(None)
        self.disable_active_tool()
        if manager.sketch_editing:
            manager.cancel_history_sketch()
            self.leave_sketch_workspace()
        elif manager.selecting_sketch_plane or manager.profile_selection_callback is not None:
            manager.cancel_pending_selection()
            self.leave_sketch_workspace()
        # Use the chosen units before any graph/display callbacks run.
        # Only a new blank Design inherits the current application default.
        manager.document_units = (getattr(self, 'default_document_units', 'mm') if fresh else state.get('units', 'mm'))
        self.isolated_visibility = None
        if (meshes := getattr(self, 'mesh_scene', None)) is not None:
            meshes.install(())
            self.model_browser.set_mesh_rows(())
        if (surfaces := getattr(self, 'surface_body_scene', None)) is not None:
            surfaces.sync(None)
            surfaces.hidden = set((state.get('view') or {}).get('hidden_surface_bodies', ()))
            self.model_browser.set_surface_body_rows(())
        self.model_browser.set_component_color_cycling(False)
        self.model_browser.reset_visibility()
        self.model_browser.set_body_appearances([])
        if setter := getattr(self.model_browser, 'set_component_opacities', None):
            setter({})
        self.model_browser.set_face_appearances([])
        self.model_browser.set_appearance_palette([])
        manager.clear_scene_selection(render=False)
        manager._clear_sketch_spatial_actors()
        for profile in manager.profiles:
            manager.plotter.remove_actor(profile['name'], render=False)
        manager.profiles.clear()
        manager.sketchs_data = state.get('legacy_sketches', {}).copy()
        manager.activated_sketch_id = None
        manager._clear_origin_planes()
        manager.clear_construction_planes()
        for plane in state.get('planes', []):
            manager.create_offset_plane(plane['base'], plane['offset'], plane.get('origin'), plane.get('normal'),
                                        label=plane.get('label'), identity=plane.get('id'))
        if (graph := state.get('graph')) is not None:
            prepared = state.pop('prepared_display', None)
            manager.install_parametric_graph(graph, reset_history=True, allow_empty=True,
                                             **({'prepared': prepared} if prepared is not None else {}))
            manager.graph_undo = state['history']['undo'].copy()
            manager.graph_redo = state['history']['redo'].copy()
        else:
            manager.parametric_graph = None
            manager.parametric_sketch_id = None
            manager._restore_result(state.get('current'))
            manager.undo_stack = state.get('undo', []).copy()
            manager.redo_stack = state.get('redo', []).copy()
            manager.graph_undo.clear()
            manager.graph_redo.clear()
            manager.timeline.entries = state.get('timeline', {}).get('entries', []).copy()
            manager.timeline.cursor = state.get('timeline', {}).get('cursor', 0)
            manager.sync_project_removals()
        from UI.model.component_graph import active_component_creation
        occurrence = state.get('active_component_occurrence')
        if active_component_creation(manager.parametric_graph, occurrence) is not None:
            manager.active_component_occurrence = occurrence
        manager.legacy_migration_redo = state.get('legacy_migration')
        manager.timeline_callback()
        self.sync_surface_bodies()
        if (visibility := state.get('visibility')) is not None:
            self.model_browser.restore_visibility(manager, visibility)
        if meshes is not None:
            restored = state.get('meshes', ())
            if any(mesh.attachment is not None for mesh in restored):
                meshes.refresh_component_frames(manager.parametric_graph,
                                                hidden_owners=getattr(self.model_browser, 'hidden_components', ()))
            meshes.install(restored)
            meshes.history.restore(state.get('mesh_history'), meshes.meshes)
            self.model_browser.set_mesh_rows(meshes.meshes)
        self.view_controls.set_component_color_cycling(state.get('component_color_cycling', False), restore=True)
        self.view_controls.restore(view)
        if fresh:
            self.plotter.enable_parallel_projection()
            view_isometric(self.plotter, mode)
            self.view_controls.sync_projection()
        if canvases is not None:
            canvases.restore(state.get('canvas_image'))
        if meshes is not None and meshes.meshes:
            manager.refresh_camera_clipping()
            self.plotter.render()
        self.set_document_path(path)
        self.recovery.path, self.recovery.last = state.get('recovery', (None, None))
        if (draft := state.get('draft')) is not None:
            manager.start_history_sketch(draft[1], draft_graph=draft[0], is_new=draft[2])
            self.action_manager_ui.activate_scetch_mode(self.tool_tabs, 'sketch')
        self.update_tool_state()

    def write_document_snapshot(self, path):
        manager = self.action_manager
        current, graph = document_model(manager)
        save_snapshot(path, current, manager.undo_stack, manager.redo_stack, manager.construction_planes,
                      {'entries': manager.timeline.entries, 'cursor': manager.timeline.cursor}, graph,
                      {'undo': manager.graph_undo, 'redo': manager.graph_redo}, self.model_browser.export_visibility(),
                      units=manager.document_units, sketch_draft=manager.recoverable_sketch(),
                      view=self.view_controls.snapshot() if hasattr(self, 'view_controls') else None,
                      meshes=self.document_meshes(), canvas_image=getattr(getattr(self, 'canvas_images', None), 'image', None))

    def document_meshes(self):
        scene = getattr(self, 'mesh_scene', None)
        return scene.meshes if scene is not None else ()

    def sync_mesh_component_frames(self):
        scene = getattr(self, 'mesh_scene', None)
        if scene is None:
            return False
        manager = self.action_manager
        manager.project_selection.mesh_scene = scene
        if not any(mesh.attachment is not None for mesh in scene.meshes):
            manager.project_selection.prune_mesh_selection()
            return False

        def draw():
            manager.refresh_camera_clipping()
            self.plotter.render()

        try:
            changed = scene.refresh_component_frames(manager.parametric_graph,
                hidden_owners=self.model_browser.hidden_components, display=draw)
        except RuntimeError as exc:
            self.report_status(str(exc))
            return False
        manager.project_selection.prune_mesh_selection()
        return changed

    def open_mesh_import(self):
        from UI.model.design_intent import ASSEMBLY_DESIGN, ASSEMBLY_MODEL_NOTICE
        from UI.model.mesh_component_document import MeshComponentFrames, attach_mesh_import

        if getattr(self.action_manager.parametric_graph, 'design_intent', None) == ASSEMBLY_DESIGN:
            translate = getattr(getattr(self, 'shell_language', None), 'text', lambda text: text)
            self.report_status(translate(ASSEMBLY_MODEL_NOTICE))
            return False
        if not self._direct_model_allowed():
            return False
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        manager = self.action_manager
        scene = self.mesh_scene
        before = scene.meshes
        graph = manager.parametric_graph
        revision = graph.to_data() if graph is not None else None
        active = getattr(manager, 'active_component_occurrence', None)
        units = manager.document_units
        frame_scope = MeshComponentFrames(graph) if active is not None else None
        try:
            if frame_scope is not None:
                frame_scope.require(active)
        except ValueError as exc:
            self.report_status(translate(str(exc)))
            return False
        documents = getattr(self, 'documents', None)
        source = getattr(documents, 'current', None)
        def current():
            return (self.mesh_scene is scene and self.action_manager is manager and scene.meshes is before
                    and getattr(self, 'documents', None) is documents and getattr(documents, 'current', None) is source
                    and manager.document_units == units and manager.parametric_graph is graph
                    and getattr(manager, 'active_component_occurrence', None) == active
                    and (graph is None or graph.to_data() == revision))

        path, _ = QtWidgets.QFileDialog.getOpenFileName(self.window, translate('Insert Mesh'), '',
                                                        translate('Mesh files (*.stl *.obj *.3mf)'))
        if not path:
            return False
        if not current():
            self.report_status(translate('The mesh collection changed; the operation was not applied.'))
            return False
        dialog = MeshImportDialog(units, self.window, translate=translate,
                                  use_file_units=Path(path).suffix.casefold() == '.3mf',
                                  destination=frame_scope.eligible[active] if frame_scope is not None else None)
        try:
            if self.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted:
                return False
            if not current():
                raise ValueError(translate('The mesh collection or active component changed; no mesh was inserted.'))
            mesh = read_mesh(path, **dialog.options())
            if frame_scope is not None:
                mesh = attach_mesh_import(mesh, active, frame_scope)
            only_mesh = not before and manager.current_part is None

            def draw():
                if only_mesh:
                    self.plotter.reset_camera(render=False)
                manager.refresh_camera_clipping()
                self.plotter.render()

            if not current():
                raise ValueError(translate('The mesh collection or active component changed; no mesh was inserted.'))
            if not self._direct_model_allowed():
                return False
            if frame_scope is not None:
                scene.refresh_component_frames(graph, hidden_owners=getattr(self.model_browser, 'hidden_components', ()))
            publish_mesh_collection(self, scene, before, (*before, mesh), display=draw,
                                    append_only=True, label='Insert Mesh')
        except (ValueError, OSError, RuntimeError) as exc:
            self.report_status(str(exc))
            return False
        finally:
            dialog.deleteLater()
        if documents is not None:
            documents.refresh()
        self.report_status(translate('Inserted mesh: {name} ({count} triangles).')
                           .format(name=mesh.name, count=mesh.geometry.triangle_count))
        return True

    def set_mesh_visibility(self, identity, visible):
        return self.set_mesh_group_visibility((identity,), visible)

    def set_mesh_group_visibility(self, identities, visible):
        from dataclasses import replace

        scene = self.mesh_scene
        before = scene.meshes
        keys = set(identities)
        after = tuple(replace(mesh, visible=visible) if mesh.identity in keys and mesh.visible != visible
                      else mesh for mesh in before)
        if all(old is new for old, new in zip(before, after)):
            return False

        def draw():
            self.action_manager.refresh_camera_clipping()
            self.plotter.render()

        try:
            publish_mesh_collection(self, scene, before, after, display=draw, visibility_only=True,
                                    label='Show Mesh Body' if visible else 'Hide Mesh Body')
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return False
        if (documents := getattr(self, 'documents', None)) is not None:
            documents.refresh()
        return True

    def sync_surface_bodies(self):
        if (scene := getattr(self, 'surface_body_scene', None)) is None:
            return
        selection = self.action_manager.project_selection
        selection.surface_scene = scene
        changed = scene.sync(self.action_manager.parametric_graph)
        selection.prune_surface_selection()
        self.model_browser.set_surface_body_rows(scene.rows)
        if changed:
            self.action_manager.refresh_camera_clipping()
            self.plotter.render()

    def set_surface_body_visibility(self, identity, visible):
        if not self.surface_body_scene.set_visible(identity, visible):
            return False
        QtCore.QTimer.singleShot(0, self.refresh_surface_visibility_rows)
        if isinstance(dialog := getattr(self,'active_operation_dialog',None),SweepDialog):
            dialog.update_surface_visibility({key for key, _, shown in self.surface_body_scene.rows if not shown})
        self.action_manager.project_selection.prune_surface_selection()
        if (spatial := getattr(self.action_manager, 'inline_spatial_session', None)) is not None:
            spatial.refresh()
        self.action_manager.refresh_camera_clipping()
        if (documents := getattr(self, 'documents', None)) is not None:
            documents.refresh()
        return True

    def refresh_surface_visibility_rows(self):
        self.model_browser.set_surface_body_rows(self.surface_body_scene.rows)

    def open_extrude_surface(self, *, edit_id=None):
        from UI.model.surface_extrude_chain import SURFACE_EXTRUDE_CHAIN, prepare_surface_extrusion_chain
        from UI.model.surface_extrude_extent import SURFACE_EXTRUDE_EXTENT
        from UI.main.surface_extrude_targets import SurfaceExtrudeSolidPicker, available_extrusion_targets

        if not self._direct_model_allowed():
            return False
        manager = self.action_manager
        graph = manager.parametric_graph
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        choose = 'Select one open sketch curve or a connected chain from the same saved sketch.'
        if graph is None:
            self.report_status(translate(choose))
            return False
        editing = None
        chain = None
        extent = None
        segment_key = None
        spline = False
        if edit_id is None:
            profiles, curves = manager.selected_sketch_operation_inputs()
            if profiles or not curves or len({source for source, _ in curves}) != 1:
                self.report_status(translate(choose))
                return False
            source_id = curves[0][0]
            # A preselection may refer to a constant closed circle, auxiliary
            # curve, or an inline/derived edge. Validate before opening the dialog.
            if not any(item.id == source_id and item.kind == 'planar_sketch' for item in graph.features):
                self.report_status(translate(choose))
                return False
            try:
                sketch = graph.results.get(source_id)
                if len(curves) == 1:
                    segment_key = curves[0][1]
                    _, spline = resolve_surface_extrusion_segment(sketch,segment_key)
                else:
                    chain = prepare_surface_extrusion_chain(sketch,tuple(key for _,key in curves))
            except (ValueError, RuntimeError) as exc:
                self.report_status(translate(str(exc)))
                return False
            initial = 10.
        else:
            editing = next((item for item in graph.features
                            if item.id == edit_id and item.kind == EXTRUDE_SURFACE_KIND), None)
            if editing is None or editing.id not in graph.results:
                return False
            source_id = editing.input_id
            initial = editing.parameters.get('distance', 10.)
            chain = editing.parameters.get(SURFACE_EXTRUDE_CHAIN)
            extent = editing.parameters.get(SURFACE_EXTRUDE_EXTENT)
            segment_key = editing.parameters.get('segment_key')
            spline = editing.parameters.get(SPLINE_SURFACE_EXTRUDE,False)
        source = next(item for item in graph.features if item.id == source_id)

        from dataclasses import replace
        from UI.main.signed_surface_review import SignedSurfaceReview

        authored = editing or Feature.create(translate('Extrude Surface'), EXTRUDE_SURFACE_KIND, {}, source_id)
        baseline = self._model_edit_baseline(manager, graph)
        plotter = manager.plotter
        targets = available_extrusion_targets(self, graph, source_id, editing, extent, chain, segment_key, translate)

        def current():
            return baseline() and manager.plotter is plotter

        def candidate(values):
            if not current():
                raise ValueError('The model changed while editing the surface.')
            distance, sides = values
            params = {'distance': distance} if distance is not None else {}
            if sides is not None:
                params[SURFACE_EXTRUDE_EXTENT] = sides
            if chain is None:
                params['segment_key'] = segment_key
            else:
                params[SURFACE_EXTRUDE_CHAIN] = chain
            if spline:
                params[SPLINE_SURFACE_EXTRUDE] = True
            step = replace(authored, parameters=params)
            draft = graph.replacing(step) if editing else graph.inserting(len(graph.features), [step])
            if not isinstance(draft.results.get(step.id), (SurfaceBody,SewnSurfaceBody)):
                raise ValueError(draft.blocked.get(step.id) or 'The surface could not be rebuilt.')
            return draft

        review = SignedSurfaceReview(plotter, authored.id, current)
        picker = SurfaceExtrudeSolidPicker(self, graph, source_id, editing, chain, segment_key, current, translate)
        dialog = ExtrudeSurfaceDialog(candidate, manager.document_units, source.name, initial, self.window,
                                      extent=extent, targets=targets, pick_solid=picker.available,
                                      preview=review, current=current, translate=translate)
        if picker.available:
            picker.attach(dialog)
        try:
            outcome = self.exec_viewport_tool(dialog)
            picker.release()
            if outcome != QtWidgets.QDialog.Accepted or dialog.candidate is None:
                return False
            if not current() or not self._direct_model_allowed():
                self.report_status(translate('The model changed while editing the surface.'))
                return False
            if dialog.candidate.to_data() == graph.to_data():
                return False
            if manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True) is False:
                return False
        finally:
            picker.release()
            dialog.clear_review()
            dialog.deleteLater()
        self.report_status(translate('Exact surface updated. The sketch was not changed.'))
        return True

    def open_revolve_surface(self, *, edit_id=None):
        from dataclasses import replace
        from build123d import GeomType

        from UI.main.panel_inputs import run_viewport_tool
        from UI.model.ModelConverter import b123d_to_pro_mesh
        from UI.model.surface_revolution import REVOLUTION_MODE, SPLINE_SURFACE_REVOLVE

        if not self._direct_model_allowed():
            return False
        manager = self.action_manager
        graph = manager.parametric_graph
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        choose = 'Select one saved open sketch line, arc or spline, then Shift-click a visible construction axis.'
        if graph is None:
            self.report_status(translate(choose))
            return False
        features = {item.id: item for item in graph.features}
        current_document = getattr(getattr(self, 'documents', None), 'current', None)
        revision = graph.to_data()
        plotter = manager.plotter
        preview_name = 'revolved-surface-preview'

        def current():
            return (self.action_manager is manager and manager.parametric_graph is graph and graph.to_data() == revision
                    and getattr(getattr(self, 'documents', None), 'current', None) is current_document)

        def preview(face):
            plotter.remove_actor(preview_name, render=False)
            if face is not None and current():
                actor = plotter.add_mesh(b123d_to_pro_mesh(face), name=preview_name, color='#75c6ed',
                                         opacity=.56, pickable=False, reset_camera=False, render=False)
                actor.UseBoundsOff()
            plotter.render()
        editing = None
        if edit_id is None:
            profiles, curves = manager.selected_sketch_operation_inputs()
            axes = []
            for identity in manager.visible_datum_planes:
                feature = features.get(identity)
                actor = manager.plotter.actors.get(manager.datum_actor_name(identity))
                if (feature is not None and feature.kind == 'datum_axis' and actor is not None
                        and actor in manager.selected_scene_actors and actor.GetVisibility() and actor.GetPickable()):
                    axes.append(identity)
            if profiles or len(curves) != 1 or len(axes) != 1:
                self.report_status(translate(choose))
                return False
            source_id, segment_key = curves[0]
            source = features.get(source_id)
            axis_id = axes[0]
            if source is None or source.kind != 'planar_sketch':
                self.report_status(translate(choose))
                return False
            try:
                _, spline = resolve_surface_extrusion_segment(graph.results.get(source_id),segment_key)
                edge, _ = surface_revolution_segment(
                    graph.results.get(source_id), segment_key, graph.results.get(axis_id), extended=True,spline=spline)
            except (ValueError, RuntimeError) as exc:
                self.report_status(translate(str(exc)))
                return False
            params = {'segment_key': segment_key, 'axis_selection': {'kind': 'datum_axis', 'feature_id': axis_id}}
            if spline:
                params[SPLINE_SURFACE_REVOLVE] = True
            default_arc = edge.geom_type == GeomType.CIRCLE
            initial = 90.
            start_full = False
        else:
            editing = features.get(edit_id)
            if editing is None or editing.kind != REVOLVE_SURFACE_KIND or edit_id not in graph.results:
                return False
            source = features[editing.input_id]
            params = editing.parameters.copy()
            axis_id = params['axis_selection']['feature_id']
            initial = params.pop('angle')
            start_full = params.pop(REVOLUTION_MODE, None) == 'full'
            try:
                edge, _ = surface_revolution_segment(
                    graph.results.get(source.id), params['segment_key'], graph.results.get(axis_id), extended=True,
                    spline=params.get(SPLINE_SURFACE_REVOLVE,False))
            except (ValueError, RuntimeError) as error:
                self.report_status(translate(str(error)))
                return False
            default_arc = edge.geom_type == GeomType.CIRCLE

        authored = editing or Feature.create(translate('Revolve Surface'), REVOLVE_SURFACE_KIND, {}, source.id)

        def candidate(angle, full):
            if not current():
                raise ValueError('The model changed while editing the surface.')
            settings = {**params, 'angle': angle}
            if full or default_arc:
                settings[REVOLUTION_MODE] = 'full' if full else 'arc'
            step = replace(authored, parameters=settings)
            staged = graph.replacing(step) if editing else graph.inserting(len(features), [step])
            result = staged.results.get(step.id)
            if result is None or staged.blocked.keys() - graph.blocked.keys():
                raise ValueError('The revolved surface could not be rebuilt.')
            return staged, result.face

        dialog = RevolveSurfaceDialog(candidate, manager.document_units,
                                      f'{source.name} / {features[axis_id].name}', initial,
                                      self.window, preview=preview, full=start_full, translate=translate)
        try:
            if run_viewport_tool(self, dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
                return False
            if not current():
                self.report_status(translate('The model changed while editing the surface.'))
                return False
            if dialog.candidate.to_data() == graph.to_data():
                return False
            manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True)
        finally:
            preview(None)
            dialog.deleteLater()
        self.report_status(translate('Exact revolved surface updated. The sketch and axis were not changed.'))
        return True

    def open_linear_solid_sweep(self, *, editing=None):
        from UI.main.solid_sweep_linear_dialog import open_linear_solid_sweep

        return open_linear_solid_sweep(self, editing=editing)

    def open_sweep_surface(self, *, edit_id=None):
        return self._open_two_sketch_surface(edit_id=edit_id, loft=False)

    def open_arc_sweep_surface(self, *, edit_id=None):
        return self._open_two_sketch_surface(edit_id=edit_id, loft=False, arc=True)

    def open_ruled_surface_loft(self, *, edit_id=None):
        from UI.main.ruled_surface_loft_dialog import open_ruled_surface_loft

        return open_ruled_surface_loft(self, edit_id=edit_id)

    def open_loft_surface(self, *, edit_id=None):
        return self._open_two_sketch_surface(edit_id=edit_id, loft=True)

    def _open_two_sketch_surface(self, *, edit_id, loft, arc=False):
        from UI.main.panel_inputs import run_viewport_tool
        from UI.model.surface_body import SURFACE_PATH_FRACTION

        if not self._direct_model_allowed():
            return False
        manager = self.action_manager
        graph = manager.parametric_graph
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        kind = LOFT_SURFACE_KIND if loft else (SWEEP_ARC_SURFACE_KIND if arc else SWEEP_SURFACE_KIND)
        choose = ('Select a straight segment, then Shift-click a second one from another saved sketch.' if loft else
                  'Select a straight section, then Shift-click a circular arc from another saved sketch.' if arc else
                  'Select an open sketch segment, then Shift-click a straight path from another saved sketch.')
        if graph is None:
            self.report_status(translate(choose))
            return False
        features = {item.id: item for item in graph.features}
        current_document = getattr(getattr(self, 'documents', None), 'current', None)
        revision = graph.to_data()

        def current():
            return (self.action_manager is manager and manager.parametric_graph is graph and graph.to_data() == revision
                    and getattr(getattr(self, 'documents', None), 'current', None) is current_document)
        profiles, curves = manager.selected_sketch_operation_inputs()
        editing = features.get(edit_id)
        if edit_id is None:
            if profiles or len(curves) != 2:
                self.report_status(translate(choose))
                return False
            (source_id, segment_key), path = curves
            paths = [path]
        else:
            if editing is None or editing.kind != kind or edit_id not in graph.results:
                return False
            source_id, segment_key = editing.input_id, editing.parameters['segment_key']
            path = (surface_loft_section(editing.parameters) if loft
                    else surface_sweep_path(editing.parameters, arc=arc))
            paths = [path]
            alternatives = [selected for selected in curves if selected[0] != source_id and selected != path
                            and selected[0] in features and features[selected[0]].kind == 'planar_sketch']
            if not profiles and len(alternatives) == 1:
                paths.append(alternatives[0])
        source = features.get(source_id)
        if (source is None or source.kind != 'planar_sketch' or any(
                path_id == source_id or path_id not in features or features[path_id].kind != 'planar_sketch'
                for path_id, _ in paths)):
            self.report_status(translate(choose))
            return False

        def candidate(path, meridian=False, fraction=1.):
            if not current():
                raise ValueError('The model changed while editing the surface.')
            if loft:
                second_id, key = path
                if editing is not None and tuple(path) == surface_loft_section(editing.parameters):
                    reverse = editing.parameters['reverse_second']
                else:
                    reverse = surface_loft_orientation(graph.results.get(source_id), segment_key,
                                                       graph.results.get(second_id), key)
                settings = {'segment_key': segment_key, 'sections': [{'sketch_id': second_id, 'segment_key': key}],
                            'reverse_second': reverse}
            else:
                settings = {'segment_key': segment_key, 'path': [list(path)]}
                if arc and meridian:
                    settings['meridian_section'] = True
                if fraction != 1.:
                    settings[SURFACE_PATH_FRACTION] = fraction
            if editing is not None:
                updated = Feature(editing.id, editing.name, kind, settings,
                                  editing.input_id, editing.suppressed)
                step = updated
                draft = graph.replacing(step)
            else:
                step = Feature.create(translate(dialog_type.title), kind, settings, source_id)
                draft = graph.inserting(len(features), [step])
            surface = draft.results.get(step.id)
            if surface is None:
                raise ValueError(draft.blocked.get(step.id, 'The surface has no valid result.'))
            return draft, surface.face

        path_types = ('Current section', 'Replacement section') if loft else ('Current path', 'Replacement path')
        labels = [(f'{features[identity].name} ({translate(path_types[i])})' if editing else features[identity].name,
                   [identity, key]) for i, (identity, key) in enumerate(paths)]
        dialog_type = LoftSurfaceDialog if loft else (ArcSweepSurfaceDialog if arc else SweepSurfaceDialog)
        preview_name = ('two-section-loft-preview' if loft else 'circular-sweep-preview' if arc
                        else 'straight-surface-sweep-preview')
        preview_actor = original_hidden = None

        def preview(face):
            nonlocal preview_actor, original_hidden
            if preview_actor is None and original_hidden is None and (face is None or not current()):
                return
            if preview_actor is not None:
                manager.plotter.remove_actor(preview_actor, render=False)
                preview_actor = None
            if original_hidden is not None:
                actor, visible = original_hidden
                if manager.plotter.actors.get(f'document-surface-{editing.id}') is actor:
                    actor.SetVisibility(visible)
                original_hidden = None
            if face is not None and current():
                from UI.model.ModelConverter import b123d_to_pro_mesh

                preview_actor = manager.plotter.add_mesh(b123d_to_pro_mesh(face), name=preview_name, color='#f4a62a',
                                                         opacity=.7, pickable=False, reset_camera=False, render=False)
                preview_actor.UseBoundsOff()
                if editing is not None:
                    actor = manager.plotter.actors.get(f'document-surface-{editing.id}')
                    if actor is not None and actor.GetVisibility():
                        original_hidden = actor, actor.GetVisibility()
                        actor.SetVisibility(False)
            manager.plotter.render()

        kwargs = {} if loft else {
            'fraction': editing.parameters.get(SURFACE_PATH_FRACTION, 1.) if editing else 1.,
            'variables': graph.values_for(editing.id if editing else None),
        }
        if arc:
            kwargs['meridian'] = bool(editing and editing.parameters.get('meridian_section'))
        dialog = None
        try:
            dialog = dialog_type(candidate, source.name, labels, self.window, preview=preview, current=current,
                                 editing=editing is not None, translate=translate, **kwargs)
            result = run_viewport_tool(self, dialog)
            preview(None)
            if result != QtWidgets.QDialog.Accepted or dialog.candidate is None:
                return False
            if not current():
                self.report_status(translate('The model changed while editing the surface.'))
                return False
            if dialog.candidate.to_data() == graph.to_data():
                return False
            manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True)
        finally:
            preview(None)
            if dialog is not None:
                dialog.deleteLater()
        message = ('Exact ruled Loft updated. Both source sketches were kept.' if loft else
                   'Exact circular Sweep updated. Both source sketches were kept.' if arc else
                   'Exact swept surface updated. Both source sketches were kept.')
        self.report_status(translate(message))
        return True

    def _selected_saved_planar_profile(self, graph):
        manager = self.action_manager
        selected = manager.extrusion_profile_indices()
        if graph is None or len(selected) != 1 or not 0 <= selected[0] < len(manager.profiles):
            raise ValueError('Select exactly one visible profile from a saved planar sketch.')
        return self._saved_planar_profile_at(
            graph, selected[0], 'Select exactly one visible profile from a saved planar sketch.',
        )

    def _saved_planar_profile_at(self, graph, at, selection_error):
        manager = self.action_manager
        if not 0 <= at < len(manager.profiles):
            raise ValueError(selection_error)
        profile = manager.profiles[at]
        source_id = profile.get('sketch_id')
        source = next((item for item in graph.features if item.id == source_id and item.kind == 'planar_sketch'), None)
        actor = manager.plotter.actors.get(profile.get('name'))
        if (source is None or profile.get('temporary') or actor is None
                or not actor.GetVisibility() or not actor.GetPickable()):
            raise ValueError(selection_error)
        sketch = graph.results.get(source_id)
        keys, faces = getattr(sketch, 'profile_keys', ()), getattr(sketch, 'profiles', ())
        index = profile.get('profile_index')
        if (type(index) is not int or not 0 <= index < min(len(faces), len(keys))
                or not keys[index] or not faces[index].is_same(profile['face'])):
            raise ValueError('The source profile is missing or ambiguous after rebuild.')
        return source_id, keys[index]

    def _selected_saved_spline_trim_profiles(self, graph, positions):
        from UI.model.trim_polynomial_spline_polygon import MAX_TRIM_HOLES

        message = 'Select one to eight visible profiles from saved planar sketches.'
        selection = self.action_manager.extrusion_profile_indices()
        if not 1 <= len(selection) <= MAX_TRIM_HOLES:
            raise ValueError(message)
        unique = {self._saved_planar_profile_at(graph, at, message) for at in selection}
        return sorted(unique, key=lambda reference: (positions[reference[0]], reference[1]))

    def open_patch_surface(self):
        if not self._direct_model_allowed():
            return False
        manager = self.action_manager
        graph = manager.parametric_graph
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        try:
            source_id, key = self._selected_saved_planar_profile(graph)
        except ValueError as exc:
            self.report_status(translate(str(exc)))
            return False
        feature = Feature.create(translate('Patch Surface'), PATCH_KIND, {'profile_key': key}, source_id)
        try:
            candidate = graph.inserting(len(graph.features), [feature])
            manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True)
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return False
        self.report_status(translate('Patch created an exact planar surface. The sketch was not changed.'))
        return True

    def open_spatial_boundary_patch(self):
        return self.open_boundary_patch(spatial=True)

    def open_boundary_patch(self, *, edit_id=None, spatial=False):
        if not self._direct_model_allowed():
            return False
        from UI.model.surface_body import ANALYTIC_PATCH_BOUNDARY, PATCH_CONIC_EDGES, SPATIAL_PATCH_BOUNDARY
        from UI.model.spatial_coons_patch import (
            COONS_SPATIAL_BOUNDARY, HIGH_ORDER_COONS_BOUNDARY, higher_polynomial_boundary,
        )
        from UI.model.planar_spline_patch import PATCH_SPLINE_EDGES, PLANAR_SPLINE_BOUNDARY
        from UI.model.planar_patch_loops import PLANAR_PATCH_LOOPS, selected_patch_components
        from UI.model.triangular_patch import TRIANGULAR_PATCH_BOUNDARY

        manager = self.action_manager
        graph = manager.parametric_graph
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        choose = ('Spatial Patch needs three polynomial or four connected solid edges.' if spatial else
                  'Select the edges of one closed planar boundary on a solid body.')
        if (graph is None or graph.latest_solid is None or graph.latest_solid is not manager.current_part
                or not manager.selected_edge_indices):
            self.report_status(translate(choose))
            return False
        editing = None
        if edit_id is not None:
            editing = next((item for item in graph.features if item.id == edit_id
                            and item.kind == BOUNDARY_PATCH_KIND), None)
            if editing is None or edit_id not in graph.results or editing.input_id != graph.latest_solid_id:
                self.report_status(translate('To reselect a Patch boundary, show its original solid result.'))
                return False
            spatial = any(editing.parameters.get(key) is True for key in
                          (SPATIAL_PATCH_BOUNDARY, COONS_SPATIAL_BOUNDARY, HIGH_ORDER_COONS_BOUNDARY,
                           TRIANGULAR_PATCH_BOUNDARY))
        try:
            edges = tuple(graph.latest_solid.edges())
            indices = manager.selected_edge_indices
            if any(not 0 <= index < len(edges) for index in indices):
                raise ValueError(choose)
            selected = [edges[index] for index in sorted(indices)]
            holes = not spatial and len(selected_patch_components(selected)) > 1
            polynomial = any(edge.geom_type in PATCH_SPLINE_EDGES for edge in selected)
            curved = not spatial and (polynomial or any(edges[index].geom_type in PATCH_CONIC_EDGES
                                                        for index in indices))
            if spatial and not (len(indices) == 4 or (len(indices) == 3 and polynomial)):
                raise ValueError('Spatial Patch needs three polynomial or four connected solid edges.')
            source_id, refs = boundary_patch_references(graph, indices, curved=curved)
            params = {'edges': refs}
            if spatial:
                if len(indices) == 3:
                    params[TRIANGULAR_PATCH_BOUNDARY] = True
                elif polynomial:
                    coons_key = HIGH_ORDER_COONS_BOUNDARY if higher_polynomial_boundary(selected) else COONS_SPATIAL_BOUNDARY
                    params[coons_key] = True
                else:
                    params[SPATIAL_PATCH_BOUNDARY] = True
            elif holes:
                params[PLANAR_PATCH_LOOPS] = True
            elif polynomial:
                params[PLANAR_SPLINE_BOUNDARY] = True
            elif curved:
                params[ANALYTIC_PATCH_BOUNDARY] = True
            if editing is None:
                name = 'Patch Spatial Boundary' if spatial else 'Patch Boundary Edges'
                feature = Feature.create(translate(name), BOUNDARY_PATCH_KIND, params, source_id)
                candidate = graph.inserting(len(graph.features), [feature])
            else:
                if editing.parameters == params:
                    return False
                feature = Feature(editing.id, editing.name, BOUNDARY_PATCH_KIND, params,
                                  editing.input_id, editing.suppressed)
                candidate = graph.replacing(feature)
            manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True)
        except (ValueError, RuntimeError) as exc:
            self.report_status(translate(str(exc)))
            return False
        self.report_status(translate('Spatial Patch updated. The source solid was not changed.' if spatial else
                                     'Exact planar Patch updated. The source solid was not changed.'))
        return True

    def open_cylindrical_offset(self, *, surface_id=None, edit_id=None):
        return self._open_analytic_side_offset(surface_id, edit_id, support='cylinder')

    def open_conical_offset(self, *, surface_id=None, edit_id=None):
        return self._open_analytic_side_offset(surface_id, edit_id, support='cone')

    def open_spherical_offset(self, *, surface_id=None, edit_id=None):
        return self._open_analytic_side_offset(surface_id, edit_id, support='sphere')

    def open_toroidal_offset(self, *, surface_id=None, edit_id=None):
        return self._open_analytic_side_offset(surface_id, edit_id, support='torus')

    def open_toroidal_sector(self, *, surface_id=None, edit_id=None):
        from UI.main.toroidal_surface_commands import open_toroidal_patch_tool
        return open_toroidal_patch_tool(self, surface_id=surface_id, edit_id=edit_id, sector=True)

    def open_toroidal_subdivision(self, *, surface_id):
        from UI.main.toroidal_subdivision_dialog import open_toroidal_subdivision
        return open_toroidal_subdivision(self, surface_id=surface_id)

    def open_toroidal_extension(self, *, surface_id=None, edit_id=None):
        from UI.main.toroidal_surface_commands import open_toroidal_patch_tool
        return open_toroidal_patch_tool(self, surface_id=surface_id, edit_id=edit_id)

    def _open_analytic_side_offset(self, surface_id, edit_id, *, support):
        from UI.model.conical_surface_offset import conical_sector, conical_solid_reference
        from UI.model.round_surface_thicken import spherical_offset_source, spherical_solid_reference
        from UI.model.toroidal_surface_tools import toroidal_solid_reference, toroidal_trim

        choices = {
            'cylinder': (CYLINDER_OFFSET_KIND, CylindricalOffsetDialog, cylindrical_rectangle,
                         cylindrical_solid_reference, 'Select one cylindrical side of the solid.',
                         'cylindrical-offset-preview', 'Exact cylindrical offset updated. The source was kept.'),
            'cone': (CONE_OFFSET_KIND, ConicalOffsetDialog, conical_sector, conical_solid_reference,
                     'Select one conical side of the solid.', 'conical-offset-preview',
                     'Exact conical offset updated. The source was kept.'),
            'sphere': (SPHERE_OFFSET_KIND, SphericalOffsetDialog, spherical_offset_source, spherical_solid_reference,
                       'Select one spherical face of the solid.', 'spherical-offset-preview',
                       'Exact spherical offset updated. The source was kept.'),
            'torus': (TORUS_OFFSET_KIND, ToroidalOffsetDialog, toroidal_trim, toroidal_solid_reference,
                      'Select one regular toroidal face of the solid.', 'toroidal-offset-preview',
                      'Exact toroidal offset updated. The source was kept.'),
        }
        kind, dialog_type, inspect_side, prepare_reference, pick_message, preview_name, status = choices[support]
        if not self._direct_model_allowed():
            return False
        from UI.model.ModelConverter import b123d_to_pro_mesh

        manager = self.action_manager
        graph = manager.parametric_graph
        if manager.active_component_occurrence is not None:
            self.report_status(self._component_context_notice())
            return False
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        if graph is None:
            self.report_status(translate(pick_message))
            return False
        current = self._model_edit_baseline(manager, graph)
        editing, settings = None, {}
        try:
            if edit_id is not None:
                editing = next((item for item in graph.features if item.id == edit_id and item.kind == kind), None)
                if editing is None or editing.id not in graph.results:
                    return False
                source_id, settings = editing.input_id, editing.parameters.copy()
            elif surface_id is not None:
                source = graph.results.get(surface_id)
                if not isinstance(source, SurfaceBody):
                    return False
                inspect_side(source.face)
                source_id = surface_id
            else:
                if graph.latest_solid is not manager.current_part:
                    raise ValueError(pick_message)
                source_id, reference = prepare_reference(graph, manager.selected_face_id)
                settings = {'face': reference}
        except (ValueError, RuntimeError) as exc:
            self.report_status(translate(str(exc)))
            return False

        def candidate(distance):
            if not current():
                raise ValueError('The model changed while editing the surface.')
            parameters = {**settings, 'distance': distance}
            if editing is not None:
                step = Feature(editing.id, editing.name, kind, parameters, source_id, editing.suppressed)
                graph_candidate = graph.replacing(step)
            else:
                step = Feature.create(translate(dialog_type.title), kind, parameters, source_id)
                graph_candidate = graph.inserting(len(graph.features), [step])
            if not isinstance(result := graph_candidate.results.get(step.id), SurfaceBody):
                raise ValueError(graph_candidate.blocked.get(step.id, 'The offset surface could not be rebuilt.'))
            return graph_candidate, result.face

        def preview(face):
            self.plotter.remove_actor(preview_name, render=False)
            if face is not None:
                self.plotter.add_mesh(b123d_to_pro_mesh(face), name=preview_name, color='#f4a62a', opacity=.7,
                                      pickable=False, reset_camera=False, render=False)
            self.plotter.render()

        dialog = dialog_type(candidate, manager.document_units, graph.feature_name(source_id),
                                         settings.get('distance', 0.), self.window,
                                         preview=preview, translate=translate)
        try:
            if self.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
                return False
            if not current() or not self._direct_model_allowed():
                self.report_status(translate('The model changed while editing the surface.'))
                return False
            if dialog.candidate.to_data() == graph.to_data():
                return False
            if manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True) is False:
                return False
        finally:
            dialog.deleteLater()
            preview(None)
        self.report_status(translate(status))
        return True

    def open_offset_review(self, *, surface_ids=()):
        from UI.main.surface_offset_review_dialog import open_offset_review

        return open_offset_review(self, surface_ids=surface_ids)

    def open_offset_surface(self, *, surface_id=None, edit_id=None):
        from UI.model.freeform_surface_offset import (FREEFORM_OFFSET_KIND, FREEFORM_SUPPORT_TYPES,
                                                      certified_offset_source, freeform_solid_reference)
        from UI.main.offset_surface_dialog import FreeformOffsetDialog,PolygonalSplineOffsetDialog
        from UI.model.polygonal_spline_offset import PRESERVE_POLYGON_OFFSET_HOLES,certified_polygonal_offset
        from UI.model.geometry_references import resolve_reference

        if not self._direct_model_allowed():
            return False
        manager = self.action_manager
        graph = manager.parametric_graph
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        if graph is None:
            self.report_status(translate('Offset Surface requires a parametric source face.'))
            return False
        def polygon_certificate(face):
            return certified_polygonal_offset(face,preserve_holes=bool(face.inner_wires()))

        def spline_source(face):
            try:
                return FREEFORM_OFFSET_KIND,certified_offset_source(face)
            except ValueError:
                return POLYGON_SPLINE_OFFSET_KIND,polygon_certificate(face)

        features = graph.features
        editing = None
        kind, certificate = SURFACE_KIND, None
        try:
            if edit_id is not None:
                editing = next((item for item in features if item.id == edit_id and item.kind in (SURFACE_KIND, FREEFORM_OFFSET_KIND, POLYGON_SPLINE_OFFSET_KIND)), None)
                if editing is None or editing.id not in graph.results:
                    return False
                source_id, settings = editing.input_id, editing.parameters.copy()
                kind = editing.kind
                if kind in (FREEFORM_OFFSET_KIND,POLYGON_SPLINE_OFFSET_KIND):
                    source_shape = graph.results.get(source_id)
                    if isinstance(source_shape, SurfaceBody):
                        face = source_shape.face
                    elif source_shape is not None and 'face' in settings:
                        index = resolve_reference(settings['face'], source_shape, source_id, tolerance=1.e-6,
                                                  body_names=graph.body_names.get(source_id))
                        face = source_shape.faces()[index]
                    else:
                        raise ValueError('The offset source is missing.')
                    certificate = (certified_polygonal_offset(face,preserve_holes=settings.get(PRESERVE_POLYGON_OFFSET_HOLES) is True)
                                   if kind==POLYGON_SPLINE_OFFSET_KIND else certified_offset_source(face))
            elif surface_id is not None:
                if not isinstance(graph.results.get(surface_id), SurfaceBody):
                    return False
                source_id, settings = surface_id, {}
                face = graph.results[surface_id].face
                if face.geom_type in FREEFORM_SUPPORT_TYPES:
                    kind, certificate = spline_source(face)
            else:
                if graph.latest_solid is not manager.current_part:
                    raise ValueError('Choose a planar face of a parametric solid.')
                solid = graph.latest_solid
                index = manager.selected_face_id
                if (solid is not None and type(index) is int and 0<=index<len(solid.faces())
                        and solid.faces()[index].geom_type in FREEFORM_SUPPORT_TYPES):
                    kind,certificate = spline_source(solid.faces()[index])
                    checked = polygon_certificate if kind==POLYGON_SPLINE_OFFSET_KIND else certified_offset_source
                    source_id,reference = freeform_solid_reference(graph,index,certify=checked)
                else:
                    source_id, reference = planar_face_reference(graph, index)
                settings = {'face': reference}
            if editing is None and kind==POLYGON_SPLINE_OFFSET_KIND and certificate.holes:
                settings[PRESERVE_POLYGON_OFFSET_HOLES]=True
            source = next(item for item in features if item.id == source_id)
        except (ValueError, RuntimeError, StopIteration) as exc:
            self.report_status(translate(str(exc) or 'The offset source is missing.'))
            return False

        if certificate is not None and getattr(manager, 'active_component_occurrence', None) is not None:
            self.report_status(self._component_context_notice())
            return False
        initial = settings.get('distance', 0.)
        from dataclasses import replace
        from UI.main.signed_surface_review import SignedSurfaceReview

        title = ('Offset Polygonal Spline Surface' if kind==POLYGON_SPLINE_OFFSET_KIND else
                 'Offset Spline Surface' if certificate is not None else 'Offset Surface')
        authored = editing or Feature.create(translate(title), kind, {}, source_id)
        baseline = self._model_edit_baseline(manager, graph)
        plotter = manager.plotter

        def current():
            return (baseline() and manager.plotter is plotter
                    and (certificate is None or getattr(manager, 'active_component_occurrence', None) is None))

        def candidate(distance):
            if not current():
                raise ValueError('The model changed while editing the surface.')
            step = replace(authored, parameters={**settings, 'distance': distance})
            draft = graph.replacing(step) if editing else graph.inserting(len(features), [step])
            if not isinstance(draft.results.get(step.id), SurfaceBody):
                raise ValueError(draft.blocked.get(step.id) or 'The surface could not be rebuilt.')
            return draft

        review = SignedSurfaceReview(plotter, authored.id, current)
        dialog_type = (PolygonalSplineOffsetDialog if kind==POLYGON_SPLINE_OFFSET_KIND else
                       FreeformOffsetDialog if certificate is not None else OffsetSurfaceDialog)
        options = {'certificate': certificate} if certificate is not None else {}
        dialog = dialog_type(candidate, manager.document_units, source.name, initial,
                             self.window, preview=review, current=current, translate=translate, **options)
        try:
            if self.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
                return False
            if not current() or not self._direct_model_allowed():
                self.report_status(translate('The model changed while editing the surface.'))
                return False
            if dialog.candidate.to_data() == graph.to_data():
                return False
            if manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True) is False:
                return False
        finally:
            dialog.clear_review()
            dialog.deleteLater()
        self.report_status(translate('Certified spline offset updated. The source geometry was kept.' if certificate is not None
                                     else 'Exact planar surface updated. The solid was not changed.'))
        return True

    def edit_sheet_development(self, feature):
        from UI.main.sheet_unfold_dialog import open_sheet_unfold_operation

        return open_sheet_unfold_operation(self, feature.kind, edit_id=feature.id)

    def open_form_plane(self, *, edit_id=None):
        from UI.main.form_plane_dialog import open_form_plane

        return open_form_plane(self, edit_id=edit_id)

    def choose_form_plane_t_mesh(self):
        from UI.main.form_t_mesh_dialog import TITLE,open_t_mesh,supports_t_mesh

        if not self._direct_model_allowed():return False
        manager=self.action_manager;graph=manager.parametric_graph
        tr=getattr(getattr(self,'shell_language',None),'text',str)
        if graph is None or manager.active_component_occurrence is not None:
            self.report_status(tr('Activate Root to use this command.'));return False
        choices={f'{i}. {item.name}':item.id for i,item in enumerate(graph.features,1)
                 if item.kind=='form_plane' and item.id in graph.results and not item.suppressed
                 and supports_t_mesh(item.parameters)}
        if not choices:
            self.report_status(tr('Choose an editable regular Form Plane before creating a T-mesh.'));return False
        stable=self._model_edit_baseline(manager,graph)
        value,accepted=self.panel_inputs.getItem(self.window,tr(TITLE),tr('Form feature'),list(choices),0,False)
        if not accepted or value not in choices or not stable() or not self._direct_model_allowed():return False
        return open_t_mesh(self,edit_id=choices[value])

    def choose_form_plane_local_tensor_basis(self):
        from UI.main.form_plane_local_tensor_basis_dialog import TITLE,open_local_tensor_basis
        from UI.model.form_plane_local_tensor_basis import supports_local_tensor_basis

        if not self._direct_model_allowed():return False
        manager=self.action_manager;graph=manager.parametric_graph
        tr=getattr(getattr(self,'shell_language',None),'text',str)
        if graph is None or manager.active_component_occurrence is not None:
            self.report_status(tr('Activate Root to use this command.'));return False
        choices={f'{i}. {item.name}':item.id for i,item in enumerate(graph.features,1)
                 if item.kind=='form_plane' and item.id in graph.results and not item.suppressed
                 and supports_local_tensor_basis(item.parameters)}
        if not choices:
            self.report_status(tr('Choose an editable regular Form Plane with independent two-axis local support.'));return False
        stable=self._model_edit_baseline(manager,graph)
        value,accepted=self.panel_inputs.getItem(self.window,tr(TITLE),tr('Form feature'),list(choices),0,False)
        if not accepted or value not in choices or not stable() or not self._direct_model_allowed():return False
        return open_local_tensor_basis(self,edit_id=choices[value])

    def choose_form_plane_row_mesh(self):
        from UI.main.form_plane_row_mesh_dialog import ROW_MESH_TITLE,open_form_plane_row_mesh,supports_row_mesh

        if not self._direct_model_allowed():return False
        manager=self.action_manager;graph=manager.parametric_graph
        tr=getattr(getattr(self,'shell_language',None),'text',str)
        if graph is None or manager.active_component_occurrence is not None:
            self.report_status(tr('Activate Root to use this command.'));return False
        choices={f'{i}. {item.name}':item.id for i,item in enumerate(graph.features,1)
                 if item.kind=='form_plane' and item.id in graph.results and not item.suppressed
                 and supports_row_mesh(item.parameters)}
        if not choices:
            self.report_status(tr('Choose an editable Form Plane with independent local row support.'));return False
        stable=self._model_edit_baseline(manager,graph)
        value,accepted=self.panel_inputs.getItem(self.window,tr(ROW_MESH_TITLE),tr('Form feature'),list(choices),0,False)
        if not accepted or value not in choices or not stable() or not self._direct_model_allowed():return False
        return open_form_plane_row_mesh(self,edit_id=choices[value])

    def choose_form_plane_lattice(self):
        from UI.main.form_plane_lattice_dialog import FORM_LATTICE_TITLE, open_form_plane_lattice
        from UI.model.form_plane_local_lattice import supports_form_local_lattice

        if not self._direct_model_allowed():
            return False
        manager = self.action_manager
        graph = manager.parametric_graph
        tr = getattr(getattr(self, 'shell_language', None), 'text', str)
        if graph is None or manager.active_component_occurrence is not None:
            self.report_status(tr('Activate Root to use this command.'))
            return False
        choices = {f'{i}. {item.name}': item.id for i, item in enumerate(graph.features, 1)
                   if item.kind == 'form_plane' and item.id in graph.results and not item.suppressed
                   and supports_form_local_lattice(item.parameters)}
        if not choices:
            self.report_status(tr('Choose an editable Form Plane with room for two local U rows and a V column.'))
            return False
        stable = self._model_edit_baseline(manager, graph)
        value, accepted = self.panel_inputs.getItem(self.window, tr(FORM_LATTICE_TITLE), tr('Form feature'),
                                                     list(choices), 0, False)
        if not accepted or value not in choices or not stable() or not self._direct_model_allowed():
            return False
        return open_form_plane_lattice(self, edit_id=choices[value])

    def choose_form_plane_cross(self):
        from UI.main.form_plane_cross_dialog import FORM_CROSS_TITLE, open_form_plane_cross
        from UI.model.form_plane_cross_refinement import supports_form_local_cross

        if not self._direct_model_allowed():
            return False
        manager = self.action_manager
        graph = manager.parametric_graph
        tr = getattr(getattr(self, 'shell_language', None), 'text', str)
        if manager.active_component_occurrence is not None:
            self.report_status(tr('Activate Root to use this command.'))
            return False
        choices = {f'{i}. {feature.name}': feature.id for i, feature in enumerate(graph.features if graph else (), 1)
                   if feature.kind == 'form_plane' and feature.id in graph.results and not feature.suppressed
                   and supports_form_local_cross(feature.parameters)}
        if not choices:
            self.report_status(tr('Choose an editable regular Form Plane with local U and V support.'))
            return False
        stable = self._model_edit_baseline(manager, graph)
        value, accepted = self.panel_inputs.getItem(self.window, tr(FORM_CROSS_TITLE), tr('Form feature'),
                                                     list(choices), 0, False)
        if not accepted or value not in choices or not stable() or not self._direct_model_allowed():
            return False
        return open_form_plane_cross(self, edit_id=choices[value])

    def open_form_bridge(self, *, edit_id=None):
        from UI.main.form_bridge_dialog import open_form_bridge

        return open_form_bridge(self, edit_id=edit_id)

    def open_form_bridge_chain(self):
        from UI.main.form_bridge_chain_dialog import open_form_bridge_chain

        return open_form_bridge_chain(self)

    def open_form_mosaic(self):
        from UI.main.form_mosaic_dialog import open_form_mosaic

        return open_form_mosaic(self)

    def open_form_t_junction(self):
        from UI.main.form_t_junction_dialog import open_form_t_junction

        return open_form_t_junction(self)

    def open_form_t_junction_joint(self, *, junction_id=None):
        from UI.main.form_t_junction_joint_dialog import open_form_t_junction_joint

        return open_form_t_junction_joint(self, junction_id=junction_id)

    def open_form_mosaic_joint(self, *, mosaic_id=None):
        from UI.main.form_mosaic_joint_dialog import open_form_mosaic_joint

        return open_form_mosaic_joint(self, mosaic_id=mosaic_id)

    def open_form_body_preflight(self, *, feature_id=None):
        from UI.main.form_body_preflight_dialog import open_form_body_preflight

        return open_form_body_preflight(self, feature_id=feature_id)

    def open_form_box(self, *, edit_id=None):
        from UI.main.form_box_dialog import open_form_box

        return open_form_box(self, edit_id=edit_id)

    def open_shared_form_box(self, *, edit_id=None):
        from UI.main.form_shared_box_dialog import open_shared_form_box

        return open_shared_form_box(self, edit_id=edit_id)

    def open_bezier_surface(self, *, edit_id=None):
        from UI.main.bezier_surface_dialog import open_bezier_surface

        return open_bezier_surface(self, edit_id=edit_id)

    def open_rail_patch(self, *, surface_id=None, edit_id=None):
        from UI.main.bezier_surface_dialog import open_rail_patch

        return open_rail_patch(self, surface_id=surface_id, edit_id=edit_id)

    def open_point_patch(self, *, surface_id=None, edit_id=None):
        return self._open_datum_patch(surface_id, edit_id, two=False)

    def open_two_point_patch(self, *, surface_id=None, edit_id=None):
        return self._open_datum_patch(surface_id, edit_id, two=True)

    def _open_datum_patch(self, surface_id, edit_id, *, two):
        if not self._direct_model_allowed():
            return False
        from UI.main.point_patch_dialog import TriangularPointPatchDialog, TriangularTwoPointPatchDialog
        from UI.model.ModelConverter import b123d_to_pro_mesh
        from UI.model.triangular_patch import TRIANGULAR_PATCH_BOUNDARY, TRIANGULAR_POINT_CONSTRAINTS

        manager = self.action_manager
        graph = manager.parametric_graph
        if graph is None:
            return False
        if manager.active_component_occurrence is not None:
            self.report_status(self._component_context_notice())
            return False
        baseline = self._model_edit_baseline(manager, graph)
        plotter = self.plotter

        def current():
            return (baseline() and self.plotter is plotter and manager.active_component_occurrence is None)

        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        features = graph.features
        kind = TWO_POINT_PATCH_KIND if two else POINT_PATCH_KIND
        dialog_type = TwoPointPatchDialog if two else PointPatchDialog
        editing = None
        current_point = None
        limit = len(features)
        if edit_id is not None:
            editing = next((item for item in features if item.id == edit_id and item.kind == kind), None)
            if editing is None or edit_id not in graph.results:
                return False
            surface_id = editing.input_id
            current_point = (interior_patch_two_ids if two else interior_patch_point_id)(editing.parameters)
            limit = next(i for i, item in enumerate(features) if item.id == edit_id)
        source_step = next((item for item in features[:limit] if item.id == surface_id),None)
        triangular = (source_step is not None and source_step.kind == BOUNDARY_PATCH_KIND
                      and source_step.parameters.get(TRIANGULAR_PATCH_BOUNDARY) is True)
        if triangular:
            dialog_type = TriangularTwoPointPatchDialog if two else TriangularPointPatchDialog
            if surface_id not in graph.results:
                self.report_status(translate('Choose an earlier native triangular Spatial Patch.'))
                return False
        else:
            try:
                rectangular_surface_edges(graph.results.get(surface_id))
            except ValueError as exc:
                self.report_status(translate(str(exc)))
                return False
        units = LENGTH_UNITS[manager.document_units]
        available = [(f"{item.name} ({', '.join(f'{v / units:.5g}' for v in graph.results[item.id])})", item.id)
                     for item in features[:limit] if item.kind == 'datum_point' and item.id in graph.results]
        if len(available) < (2 if two else 1):
            self.report_status(translate('Create two construction points before running Two-Point Patch.' if two
                                         else 'Create a construction point before running Point Patch.'))
            return False

        def candidate(point_id):
            if not current():
                raise ValueError('The model changed while editing the surface.')
            params = {'point_ids': list(point_id)} if two else {'point_id': point_id}
            if triangular:
                params[TRIANGULAR_POINT_CONSTRAINTS] = True
            if editing is not None:
                step = Feature(editing.id, editing.name, kind, params, surface_id, editing.suppressed)
                draft = graph.replacing(step)
            else:
                step = Feature.create(translate(dialog_type.title), kind, params, surface_id)
                draft = graph.inserting(len(features), [step])
            result = draft.results.get(step.id)
            if result is None:
                raise ValueError('Could not rebuild the point patch.')
            if editing is None and draft.latest_solid is not graph.latest_solid:
                raise ValueError('The point patch could not be created without changing the solid.')
            return draft, result.face

        face_preview, point_preview = 'interior-point-patch-preview', 'interior-point-patch-target'
        def preview(face, point_id):
            for name in (face_preview, point_preview):
                plotter.remove_actor(name, render=False)
            if (face is not None or point_id is not None) and not current():
                plotter.render()
                return
            if face is not None:
                plotter.add_mesh(b123d_to_pro_mesh(face), name=face_preview, color='#f4a62a', opacity=.7,
                                      pickable=False, reset_camera=False, render=False)
            ids = (point_id if two else (point_id,)) if point_id is not None else ()
            points = [tuple(graph.results[identity]) for identity in ids if identity is not None]
            if points:
                plotter.add_mesh(pv.PolyData(np.asarray(points)), name=point_preview,
                                      color='#f4a62a', point_size=12, lighting=False, pickable=False,
                                      reset_camera=False, render=False)
            plotter.render()

        dialog = dialog_type(candidate, graph.feature_name(surface_id), available, current_point, preview,
                                  self.window, translate=translate)
        try:
            if self.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
                return False
            if not current():
                self.report_status(translate('The model changed while editing the surface.'))
                return False
            if dialog.candidate.to_data() == graph.to_data():
                return False
            manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True)
        finally:
            dialog.deleteLater()
            preview(None, None)
        if two:
            feature_id = editing.id if editing is not None else manager.parametric_graph.features[-1].id
            result = manager.parametric_graph.results[feature_id]
            a, b = result.point_errors_mm
            self.report_status(translate('Two-Point Patch updated. Measured point deviations: {first:.6g} mm and '
                                         '{second:.6g} mm (maximum allowed 0.0001 mm).').format(first=a, second=b))
        else:
            self.report_status(translate('Triangular Patch updated. The boundary and construction point were kept.'
                                         if triangular else 'Point Patch updated. The rectangular boundary and the construction point were kept.'))
        return True

    def open_convex_stitch(self, *, surface_id=None):
        return self.open_closed_stitch(surface_id=surface_id, mode='convex_planar')

    def open_capped_stitch(self, *, surface_id=None):
        return self.open_closed_stitch(surface_id=surface_id, mode='capped_rotational')

    def open_closed_stitch(self, *, surface_id=None, edit_id=None, mode=None):
        from UI.model.convex_surface_stitch import CONVEX_PLANAR_STITCH, MIN_CLOSED_FACES, convex_planar_boundary
        from UI.model.capped_surface_stitch import (CAPPED_ROTATIONAL_STITCH, rotational_side_boundary,
                                                   rotational_disk_boundary)
        from UI.model.manifold_surface_stitch import MANIFOLD_STITCH_MODE
        from UI.model.cavity_surface_stitch import CAVITY_STITCH_MODE
        from UI.model.independent_surface_stitch import INDEPENDENT_STITCH_MODE
        if not self._direct_model_allowed():
            return False
        manager = self.action_manager
        graph = manager.parametric_graph
        if graph is None or graph.latest_solid is not manager.current_part:
            return False
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        features = graph.features
        limit = len(features)
        base_id = graph.latest_solid_id
        selected = ()
        editing = None
        if edit_id is not None:
            editing = next((item for item in features if item.id == edit_id and item.kind == CLOSED_STITCH_KIND), None)
            if editing is None or edit_id not in graph.results:
                return False
            surface_id = editing.input_id
            mode = editing.parameters.get('mode')
            if mode in (MANIFOLD_STITCH_MODE,CAVITY_STITCH_MODE,INDEPENDENT_STITCH_MODE):
                return self.open_manifold_stitch(edit_id=edit_id,cavities=mode==CAVITY_STITCH_MODE,
                                                 independent=mode==INDEPENDENT_STITCH_MODE)
            selected = closed_stitch_surface_ids(surface_id, editing.parameters)[1:]
            base_id = editing.parameters['base_id']
            limit = next(i for i, item in enumerate(features) if item.id == edit_id)
        convex, rotational = mode == CONVEX_PLANAR_STITCH, mode == CAPPED_ROTATIONAL_STITCH
        first = rotational_side_boundary if rotational else convex_planar_boundary if convex else rectangular_surface_edges
        rest = rotational_disk_boundary if rotational else first
        title = ('Stitch Capped Rotational Solid' if rotational else
                 'Stitch Convex Planar Solid' if convex else 'Stitch Six Rectangles into a Solid')
        try:
            first(graph.results.get(surface_id))
        except ValueError as exc:
            self.report_status(translate(str(exc) if convex or rotational else 'Choose the first rectangular surface in the Browser.'))
            return False
        available = []
        for index, identity, name, result in graph.surface_body_steps():
            if identity == surface_id or index > limit:
                continue
            try:
                rest(result)
            except ValueError:
                continue
            available.append((f'{name} · {translate("Timeline")} {index}', identity))
        if len(available) < (2 if rotational else MIN_CLOSED_FACES - 1 if convex else 5):
            self.report_status(translate('Not enough earlier supported surfaces to stitch a solid.'))
            return False

        def candidate(ids):
            params = {'base_id': base_id, 'surface_ids': ids}
            if mode is not None:
                params['mode'] = mode
            if editing is not None:
                changed = Feature(editing.id, editing.name, CLOSED_STITCH_KIND, params, surface_id, editing.suppressed)
                return graph.replacing(changed)
            step = Feature.create(translate(title), CLOSED_STITCH_KIND, params, surface_id)
            return graph.inserting(limit, [step])

        dialog = ClosedStitchDialog(candidate, graph.feature_name(surface_id), available, selected,
                                    self.window, translate=translate, convex=convex, rotational=rotational)
        try:
            if self.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
                return False
            if manager.parametric_graph is not graph:
                self.report_status(translate('The model changed while editing the surface.'))
                return False
            if dialog.candidate.to_data() == graph.to_data():
                return False
            manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True)
        finally:
            dialog.deleteLater()
        self.report_status(translate('Watertight stitched solid updated. All original surfaces were kept.'))
        return True

    def open_cavity_stitch(self, *, surface_ids=()):
        return self.open_manifold_stitch(surface_ids=surface_ids,cavities=True)

    def open_independent_stitch(self, *, surface_ids=()):
        return self.open_manifold_stitch(surface_ids=surface_ids,independent=True)

    def open_manifold_stitch(self, *, surface_ids=(), edit_id=None,cavities=False,independent=False):
        from dataclasses import replace

        from UI.main.manifold_stitch_dialog import ManifoldStitchDialog
        from UI.model.manifold_surface_stitch import MANIFOLD_STITCH_MODE, MIN_MANIFOLD_SOURCES
        from UI.model.cavity_surface_stitch import CAVITY_STITCH_MODE
        from UI.model.independent_surface_stitch import INDEPENDENT_STITCH_MODE

        if not self._direct_model_allowed():
            return False
        manager = self.action_manager
        graph = manager.parametric_graph
        if graph is None or graph.latest_solid is not manager.current_part or manager.active_component_occurrence is not None:
            return False
        tr = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        baseline = self._model_edit_baseline(manager, graph)

        def current():
            return baseline() and manager.active_component_occurrence is None

        mode=INDEPENDENT_STITCH_MODE if independent else CAVITY_STITCH_MODE if cavities else MANIFOLD_STITCH_MODE
        title=('Stitch Separate Closed Solids' if independent else
               'Stitch Solid with Cavities' if cavities else 'Stitch Closed Manifold Solid')
        editing, limit = None, len(graph.features)
        base_id, selected = graph.latest_solid_id, tuple(surface_ids)
        if edit_id is not None:
            editing = graph.feature_step(edit_id)
            if (editing is None or editing.kind != CLOSED_STITCH_KIND or edit_id not in graph.results
                    or editing.parameters.get('mode') != mode):
                return False
            limit = next(i for i, step in enumerate(graph.features) if step.id == edit_id)
            base_id = editing.parameters['base_id']
            selected = closed_stitch_surface_ids(editing.input_id, editing.parameters)
        hidden = set(getattr(getattr(self, 'surface_body_scene', None), 'hidden', ()))
        saved = set(selected) if editing is not None else set()
        available = [(f'{name} · {tr("Timeline")} {row}', identity)
                     for row, identity, name, _ in graph.surface_body_steps()
                     if row <= limit and (identity not in hidden or identity in saved)]
        if len(available) < MIN_MANIFOLD_SOURCES:
            self.report_status(tr('Show at least two earlier native surfaces before starting Independent Stitch.' if independent else
                                  'Show at least two earlier native surfaces before starting Cavity Stitch.' if cavities else
                                  'Show at least two earlier native surfaces before starting Closed Manifold Stitch.'))
            return False
        allowed = {identity for _, identity in available}

        def review(ids):
            if not current() or not set(ids) <= allowed:
                raise ValueError('The model changed while editing the surface.')
            first, *rest = ids
            params = {'mode': mode, 'surface_ids': rest, 'base_id': base_id}
            if editing is None:
                step = Feature.create(tr(title), CLOSED_STITCH_KIND, params, first)
                draft = graph.inserting(limit, [step])
            else:
                step = replace(editing, input_id=first, parameters=params)
                draft = graph if step == editing else graph.replacing(step)
            if step.id not in draft.results or draft.blocked.keys() - graph.blocked.keys():
                raise ValueError(draft.blocked.get(step.id, 'A later operation could not rebuild after Closed Manifold Stitch.'))
            solids=draft.results[step.id].solids()
            if independent:
                from build123d import Compound

                prior=graph.results.get(base_id)
                count=len(prior.solids()) if prior is not None else 0
                return draft,Compound(solids[count:])
            return draft,solids[-1]

        overlays=[]

        def preview(solid):
            plotter=manager.plotter
            if not overlays and (solid is None or not current()):
                return
            for actor in overlays:
                plotter.remove_actor(actor,render=False)
            overlays.clear()
            if solid is not None and current():
                from UI.model.ModelConverter import b123d_to_pro_mesh
                from build123d import Compound

                shapes=((solid,'closed-manifold-stitch-preview','#51bbac',.68),)
                if independent:
                    colors=('#51bbac','#ef9d57','#88abef','#e493c7','#b6ce68','#9f91ea')
                    shapes=tuple((body,f'independent-stitch-preview-{index}',colors[index],.7)
                                 for index,body in enumerate(solid.solids()))
                elif cavities:
                    shells=list(solid.shells())
                    outer=max(shells,key=lambda shell:float(np.prod(tuple(shell.bounding_box().size))))
                    inner=Compound([shell for shell in shells if not shell.is_same(outer)])
                    shapes=((outer,'closed-manifold-stitch-preview','#51bbac',.30),
                            (inner,'cavity-stitch-inner-preview','#ef9d57',.72))
                for shape,name,color,opacity in shapes:
                    actor=plotter.add_mesh(b123d_to_pro_mesh(shape),name=name,color=color,opacity=opacity,
                                           pickable=False,reset_camera=False,render=False)
                    actor.UseBoundsOff()
                    overlays.append(actor)
            plotter.render()

        dialog = None
        try:
            dialog = ManifoldStitchDialog(self.window, available, selected, build=review, show=preview,
                                          current=current, translate=tr,cavities=cavities,independent=independent)
            accepted = self.exec_viewport_tool(dialog) == QtWidgets.QDialog.Accepted
            preview(None)
            if not accepted or dialog.candidate is None:
                return False
            if not current():
                self.report_status(tr('The model changed while editing the surface.'))
                return False
            if dialog.candidate is graph:
                return False
            manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True)
        finally:
            preview(None)
            if dialog is not None:
                dialog.deleteLater()
        self.report_status(tr('Separate watertight solids updated. All original surfaces were kept.' if independent else
                              'Watertight stitched solid updated. All original surfaces were kept.'))
        return True

    def open_tolerant_stitch(self, *, surface_id=None, edit_id=None):
        if not self._direct_model_allowed():
            return False
        manager = self.action_manager
        graph = manager.parametric_graph
        if graph is None:
            return False
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        features = graph.features
        limit, editing, initial = len(features), None, {}
        if edit_id is not None:
            editing = next((item for item in features if item.id == edit_id and
                            item.kind == TOLERANT_OPEN_SHELL_KIND), None)
            if editing is None or edit_id not in graph.results:
                return False
            surface_id = editing.input_id
            initial = editing.parameters.copy()
            limit = next(i for i, item in enumerate(features) if item.id == edit_id)
        unit = manager.document_units

        def edge_choices(source, identity):
            scale = LENGTH_UNITS[unit]
            return [(translate('Edge {index} at ({point})').format(
                        index=i, point=', '.join(f'{v / scale:.5g}' for v in edge.center())), edge, ref)
                    for i, (edge, ref) in enumerate(planar_extend_edge_references(source, identity), 1)]

        try:
            first = edge_choices(graph.results.get(surface_id), surface_id)
            if editing is not None:
                other_id = initial['second_surface_id']
                _, initial['first_index'] = resolve_planar_extend_edge(graph.results[surface_id], surface_id,
                                                                      initial['first_edge'])
                _, initial['second_index'] = resolve_planar_extend_edge(graph.results[other_id], other_id,
                                                                       initial['second_edge'])
        except (ValueError, RuntimeError) as exc:
            self.report_status(translate(str(exc)))
            return False
        others = []
        for index, identity, name, result in graph.surface_body_steps():
            if identity == surface_id or index > limit:
                continue
            try:
                choices = edge_choices(result, identity)
            except (ValueError, RuntimeError):
                continue
            others.append((identity, f'{name} · {translate("Timeline")} {index}', choices))
        if not others:
            self.report_status(translate('Tolerant Stitch needs two rectangular surface bodies.'))
            return False

        baseline_current = self._model_edit_baseline(manager, graph)
        plotter = self.plotter
        highlights = {}
        def highlight(first_edge, second_edge):
            changed = False
            for name, edge, color in zip(('tolerant-stitch-edge-first', 'tolerant-stitch-edge-second'),
                                          (first_edge, second_edge), ('#f4a62a', '#eb76ad')):
                prior = highlights.pop(name, None)
                if prior is not None and plotter.actors.get(name) is prior:
                    plotter.remove_actor(prior, render=False)
                    changed = True
                if edge is None or not baseline_current() or self.plotter is not plotter:
                    continue
                actor = highlights[name] = plotter.add_mesh(manager.sketch_edge_mesh(edge), name=name, color=color,
                                                            line_width=6., reset_camera=False, pickable=False, render=False)
                actor.UseBoundsOff()
                mapper = actor.GetMapper()
                mapper.SetResolveCoincidentTopologyToPolygonOffset()
                mapper.SetRelativeCoincidentTopologyLineOffsetParameters(-6., -6.)
                changed = True
            if changed:
                plotter.render()

        def candidate(params):
            if not baseline_current() or self.plotter is not plotter:
                raise ValueError('The model changed while editing the surface.')
            if editing is not None:
                step = Feature(editing.id, editing.name, TOLERANT_OPEN_SHELL_KIND, params, surface_id, editing.suppressed)
                draft = graph.replacing(step)
            else:
                step = Feature.create(translate('Stitch Two Faces with Gap Tolerance'), TOLERANT_OPEN_SHELL_KIND,
                                      params, surface_id)
                draft = graph.inserting(limit, [step])
            result = draft.results.get(step.id)
            if not isinstance(result, SewnSurfaceBody):
                raise ValueError(draft.blocked.get(step.id) or 'The surface could not be rebuilt.')
            return draft, self._tolerant_stitch_report(result, translate)

        dialog = TolerantStitchDialog(candidate, (graph.feature_name(surface_id), first), others, initial,
                                      unit, highlight, self.window, translate=translate)
        try:
            if self.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
                return False
            if not baseline_current() or not self._direct_model_allowed():
                self.report_status(translate('The model changed while editing the surface.'))
                return False
            if dialog.candidate.to_data() == graph.to_data():
                return False
            if manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True) is False:
                return False
        finally:
            dialog.deleteLater()
            highlight(None, None)
        self.report_status(dialog.report)
        return True

    @staticmethod
    def _tolerant_stitch_report(shell, translate):
        return translate('Measured gap: {gap:.6g} mm; verified geometric seam deviation: {deviation:.6g} mm; '
                         'OCC topology tolerance: {native:.6g} mm.').format(
            gap=shell.seam_gap_mm, deviation=shell.geometric_bound_mm, native=shell.kernel_tolerance_mm)

    def open_planar_stitch(self, *, surface_id=None, edit_id=None):
        return self._open_surface_stitch(surface_id, edit_id, PLANAR_STITCH_KIND, StitchSurfaceDialog)

    def open_shell_stitch(self, *, surface_id=None, edit_id=None):
        return self._open_surface_stitch(surface_id, edit_id, OPEN_SHELL_STITCH_KIND, OpenShellStitchDialog)

    def _open_surface_stitch(self, surface_id, edit_id, kind, dialog_type):
        if not self._direct_model_allowed():
            return False
        from build123d import GeomType

        manager = self.action_manager
        graph = manager.parametric_graph
        if graph is None:
            return False
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        features = graph.features
        editing = None
        selected = None
        limit = len(features)
        if edit_id is not None:
            editing = next((item for item in features if item.id == edit_id and item.kind == kind), None)
            if editing is None or edit_id not in graph.results:
                return False
            surface_id = editing.input_id
            selected = planar_stitch_second_id(editing.parameters)
            limit = next(i for i, item in enumerate(features) if item.id == edit_id)
        planar = {identity: (f'{name} · {translate("Timeline")} {index}', index)
                  for index, identity, name, result in graph.surface_body_steps()
                  if isinstance(result, SurfaceBody) and result.face.geom_type == GeomType.PLANE}
        if surface_id not in planar:
            self.report_status(translate('Choose the first planar surface in the Browser.'))
            return False
        available = [(name, identity) for identity, (name, index) in planar.items()
                     if identity != surface_id and index <= limit]
        if not available:
            self.report_status(translate('Stitch needs two distinct single-face surface bodies.'))
            return False

        baseline_current = self._model_edit_baseline(manager, graph)

        def candidate(second_id):
            if not baseline_current():
                raise ValueError('The model changed while editing the surface.')
            params = {'second_surface_id': second_id}
            if editing is not None:
                changed = Feature(editing.id, editing.name, kind, params, surface_id, editing.suppressed)
                return graph.replacing(changed)
            step = Feature.create(translate(dialog_type.title), kind, params, surface_id)
            return graph.inserting(limit, [step])

        dialog = dialog_type(candidate, planar[surface_id][0], available, selected,
                                     self.window, translate=translate)
        try:
            if self.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
                return False
            if not baseline_current() or not self._direct_model_allowed():
                self.report_status(translate('The model changed while editing the surface.'))
                return False
            if dialog.candidate.to_data() == graph.to_data():
                return False
            if manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True) is False:
                return False
        finally:
            dialog.deleteLater()
        message = ('Exact open shell updated. Both original surfaces were kept.' if kind == OPEN_SHELL_STITCH_KIND
                   else 'Exact stitched planar copy updated. Both originals were kept.')
        self.report_status(translate(message))
        return True

    def open_copy_form_chain_shell(self, surface_id):
        from UI.main.form_chain_shell_dialog import open_copy_form_chain_shell

        return open_copy_form_chain_shell(self, surface_id)

    def open_copy_form_chain_charts(self, surface_id):
        from UI.main.form_chain_surface_dialog import open_copy_form_chain_charts

        return open_copy_form_chain_charts(self, surface_id)

    def open_unstitch_surface(self, surface_id):
        if not self._direct_model_allowed():
            return False
        manager = self.action_manager
        graph = manager.parametric_graph
        result = graph.results.get(surface_id) if graph is not None else None
        if (not isinstance(result, SewnSurfaceBody) or result.operation not in (OPEN_SHELL_STITCH_KIND, TOLERANT_OPEN_SHELL_KIND, EXTEND_HINGED_SURFACE_KIND, 'surface_body_pattern')
                or len(result.source_ids) != 2):
            return False
        from UI.model.ModelConverter import b123d_to_pro_mesh
        from UI.model.surface_body import unstitch_selection

        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        current = self._model_edit_baseline(manager, graph)
        features = graph.features
        labels = {feature.id: f'{feature.name} · {translate("Timeline")} {i}'
                  for i, feature in enumerate(features, 1)}
        if any(identity not in labels for identity in result.source_ids):
            return False

        def candidate(identities):
            if not current():
                raise ValueError('The model changed while editing the surface.')
            if not identities or not set(identities).issubset(result.source_ids):
                raise ValueError('Select at least one sewn face.')
            steps = [Feature.create(translate('Unstitch Face {index}').format(index=i + 1), UNSTITCH_SURFACE_KIND,
                                    unstitch_selection(result, identity), surface_id)
                     for i, identity in enumerate(result.source_ids) if identity in identities]
            draft = graph.inserting(len(features), steps)
            if any(step.id not in draft.results for step in steps):
                raise ValueError('Could not identify the exact sewn face to extract.')
            return draft

        previews = ('unstitch-first-face-preview', 'unstitch-second-face-preview')
        colors = ('#f4a62a', '#eb76ad')

        def highlight(index, enabled):
            if not enabled or not current():
                self.plotter.remove_actor(previews[index], render=False)
            else:
                preview_face = unstitch_surface_face(result, unstitch_selection(result, result.source_ids[index])).face
                mesh = b123d_to_pro_mesh(preview_face)
                actor = self.plotter.add_mesh(mesh, name=previews[index], color=colors[index], opacity=.8,
                                              lighting=False, pickable=False, reset_camera=False, render=False)
                mapper = actor.GetMapper()
                mapper.SetResolveCoincidentTopologyToPolygonOffset()
                mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-6., -6.)
            self.plotter.render()

        options = [(translate('Face {index}: {source}').format(index=i, source=labels[identity]), identity)
                   for i, identity in enumerate(result.source_ids, 1)]
        selected = manager.project_selection.shell_region(surface_id)
        dialog = UnstitchSurfaceDialog(candidate, labels[surface_id], options, highlight, self.window,
                                       initial=selected.source_face_ids if selected is not None else (), translate=translate)
        try:
            if self.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
                return False
            if not current() or not self._direct_model_allowed():
                self.report_status(translate('The model changed while editing the surface.'))
                return False
            if manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True) is False:
                return False
        finally:
            dialog.deleteLater()
            for name in previews:
                self.plotter.remove_actor(name, render=False)
            self.plotter.render()
        self.report_status(translate('Selected faces were extracted as separate exact surfaces. The shell was kept.'))
        return True

    def open_extract_solid_faces(self):
        from UI.model.ModelConverter import b123d_to_pro_mesh
        from UI.model.extract_solid_face import extract_solid_face, solid_face_extraction_reference
        from UI.model.surface_body import EXTRACT_SOLID_FACE_KIND

        if not self._direct_model_allowed():
            return False
        manager = self.action_manager
        graph = manager.parametric_graph
        tr = getattr(getattr(self, 'shell_language', None), 'text', str)
        indices = sorted(set(getattr(manager, 'selected_face_ids', ())))
        if (graph is None or graph.latest_solid is None or graph.latest_solid is not manager.current_part
                or manager.active_component_occurrence is not None or not 1 <= len(indices) <= 8):
            self.report_status(tr('Select between one and eight solid faces to extract.'))
            return False
        current = self._model_edit_baseline(manager, graph)
        source, source_id = graph.latest_solid, graph.latest_solid_id
        names = graph.body_names[source_id]
        try:
            references = [solid_face_extraction_reference(graph, index) for index in indices]
        except (ValueError, RuntimeError) as error:
            self.report_status(tr(str(error)))
            return False

        def candidate(chosen):
            if not current() or manager.active_component_occurrence is not None:
                raise ValueError('The model changed while editing the surface.')
            steps = [Feature.create(tr('Extract Solid Face {index}').format(index=index + 1), EXTRACT_SOLID_FACE_KIND,
                                    {'face': ref}, source_id)
                     for index, ref in zip(indices, references, strict=True) if index in chosen]
            if not steps:
                raise ValueError('Select a solid face to extract.')
            draft = graph.inserting(len(graph.features), steps)
            if any(step.id not in draft.results for step in steps) or draft.latest_solid is not source:
                raise ValueError('Could not extract an independent exact face.')
            return draft

        keys = [f'extract-solid-face-preview-{i}' for i in indices]
        plotter = self.plotter

        def highlight(index, enabled):
            plotter.remove_actor(keys[index], render=False)
            if enabled and current():
                copied = extract_solid_face(source, source_id, {'face': references[index]}, names).face
                actor = plotter.add_mesh(b123d_to_pro_mesh(copied), name=keys[index], color='#f4a62a', opacity=.7,
                                         lighting=False, pickable=False, reset_camera=False, render=False)
                mapper = actor.GetMapper()
                mapper.SetResolveCoincidentTopologyToPolygonOffset()
                mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-6., -6.)
            plotter.render()

        choices = [(tr('Solid Face {number}').format(number=i + 1), i) for i in indices]
        dialog = UnstitchSurfaceDialog(candidate, graph.feature_name(source_id), choices, highlight, self.window,
                                       solid=True, translate=tr)
        try:
            if self.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
                return False
            if not current() or manager.active_component_occurrence is not None:
                self.report_status(tr('The model changed while editing the surface.'))
                return False
            return manager.install_parametric_graph(dialog.candidate, preserve_camera=True) is not False
        finally:
            dialog.deleteLater()
            for key in keys:
                plotter.remove_actor(key, render=False)
            plotter.render()

    def inspect_open_shell(self, surface_id):
        if not self._direct_model_allowed():
            return False
        manager = self.action_manager
        graph = manager.parametric_graph
        shell = graph.results.get(surface_id) if graph is not None else None
        if not isinstance(shell, SewnSurfaceBody):
            return False
        from UI.model.form_bridge_chain import FORM_BRIDGE_CHAIN_KIND
        from UI.model.form_plane_mosaic import FORM_MOSAIC_KIND
        from UI.model.form_t_junction import FORM_T_JUNCTION_KIND
        from UI.model.form_chain_surface import FORM_CHAIN_SHELL_KIND

        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        perimeter = shell.free_edges
        audit = None
        if shell.operation == FORM_CHAIN_SHELL_KIND:
            from UI.model.form_chain_shell_inspection import inspect_linked_form_shell

            audit = inspect_linked_form_shell(graph, surface_id)
            if not audit.passed:
                self._report_failed_linked_shell_inspection(graph, audit, translate)
                return True
            perimeter = audit.perimeter
        elif shell.operation in (FORM_MOSAIC_KIND,FORM_T_JUNCTION_KIND):
            from UI.model.form_body_preflight import inspect_form_body

            review = inspect_form_body(graph, surface_id)
            if not review.passed:
                self._report_failed_linked_shell_inspection(graph, review, translate)
                return True

        preview = 'sewn-shell-open-edge-inspection'
        actor = self.surface_body_scene.actors.get(surface_id)
        visible = actor is not None and actor.GetVisibility()
        shown = visible and bool(perimeter)
        try:
            if shown:
                mesh = pv.merge([manager.sketch_edge_mesh(edge) for edge in perimeter], merge_points=False)
                wire = self.plotter.add_mesh(mesh, name=preview, color='#f4a62a', line_width=5.,
                                             lighting=False, pickable=False, reset_camera=False, render=False)
                mapper = wire.GetMapper()
                mapper.SetResolveCoincidentTopologyToPolygonOffset()
                mapper.SetRelativeCoincidentTopologyLineOffsetParameters(-6., -6.)
                self.plotter.render()
            face_count, boundary_count = len(shell.shell.faces()), len(perimeter)
            if audit is not None or shell.operation in (FORM_BRIDGE_CHAIN_KIND, FORM_MOSAIC_KIND, FORM_T_JUNCTION_KIND):
                seams = audit.seam_count if audit is not None else len(shell.shell.edges()) - boundary_count
                details = translate('{faces} faces, {seams} shared seams, {edges} open boundary edges.').format(
                    faces=face_count, seams=seams, edges=boundary_count)
            else:
                details = translate('{faces} faces, one shared seam, {edges} open boundary edges.').format(
                    faces=face_count, edges=boundary_count)
            if audit is not None:
                details += '\n' + translate('The saved linked shell is independent of its Form source. The open perimeter is expected.')
            if shell.operation == TOLERANT_OPEN_SHELL_KIND:
                details += '\n' + self._tolerant_stitch_report(shell, translate)
            if not visible:
                details += '\n' + translate('Show the shell to highlight its open edges.')
            QtWidgets.QMessageBox.information(self.window, translate('Inspect Open Shell'), details)
        finally:
            if shown:
                self.plotter.remove_actor(preview, render=True)
        return True

    def _report_failed_linked_shell_inspection(self, graph, audit, translate):
        from UI.main.form_bridge_quilt_preview import tolerance_caption, tolerance_row

        issue = audit.issue
        details = [translate(issue.message)]
        keys = tuple(dict.fromkeys((*issue.features, *(owner.feature_id for owner in issue.boundaries))))
        operands = {key: (graph.feature_name(key) or key, None) for key in keys}
        if issue.features:
            details.append(translate('Faces to check: {faces}.').format(
                faces=', '.join(operands[key][0] for key in issue.features)))
        if audit.findings:
            for finding in audit.findings:
                details.append(tolerance_row(finding, operands, translate))
                details.append(tolerance_caption(finding, translate))
        elif issue.boundaries:
            details.append(translate('Shell sides to check: {sides}.').format(sides=', '.join(
                f'{operands[owner.feature_id][0]} ({owner.side.upper()})' for owner in issue.boundaries)))
        QtWidgets.QMessageBox.warning(self.window, translate('Inspect Open Shell'), '\n'.join(details))

    def open_extend_opposite(self, *, surface_id=None, edit_id=None):
        if not self._direct_model_allowed():
            return False
        from UI.model.ModelConverter import b123d_to_pro_mesh

        manager = self.action_manager
        graph = manager.parametric_graph
        if graph is None:
            return False
        current = self._model_edit_baseline(manager, graph)
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        features = graph.features
        editing = None
        selected, initial = (-1, -1), (10., 10.)
        if edit_id is not None:
            editing = next((item for item in features if item.id == edit_id and
                            item.kind == EXTEND_OPPOSITE_SURFACE_KIND), None)
            if editing is None or edit_id not in graph.results:
                return False
            surface_id = editing.input_id
        scene = getattr(self, 'surface_body_scene', None)
        source_actor = scene.actors.get(surface_id) if scene is not None else None
        if source_actor is None or not source_actor.GetVisibility():
            self.report_status(translate('Show the source surface in the Browser before selecting an edge.'))
            return False
        source = graph.results.get(surface_id)
        try:
            choices = planar_extend_edge_references(source, surface_id)
            if editing is not None:
                selected = tuple(resolve_planar_extend_edge(source, surface_id, editing.parameters[f'{side}_edge'])[1]
                                 for side in ('first', 'second'))
                initial = tuple(editing.parameters[f'{side}_distance'] for side in ('first', 'second'))
        except (ValueError, RuntimeError) as exc:
            self.report_status(translate(str(exc)))
            return False

        def candidate(params):
            if not current():
                raise ValueError('The model changed while editing the surface.')
            if editing is not None:
                step = Feature(editing.id, editing.name, EXTEND_OPPOSITE_SURFACE_KIND, params, surface_id, editing.suppressed)
                draft = graph.replacing(step)
            else:
                step = Feature.create(translate('Extend Two Opposite Edges'), EXTEND_OPPOSITE_SURFACE_KIND, params, surface_id)
                draft = graph.inserting(len(features), [step])
            return draft, draft.results[step.id].face

        edge_names = ('opposite-extend-first-edge', 'opposite-extend-second-edge')
        preview_name = 'opposite-extend-face-preview'
        def show_edges(first, second):
            for name, edge, color in zip(edge_names, (first, second), ('#f4a62a', '#eb76ad')):
                self.plotter.remove_actor(name, render=False)
                if edge is not None and current():
                    actor = self.plotter.add_mesh(manager.sketch_edge_mesh(edge), name=name, color=color,
                                                  line_width=6., reset_camera=False, pickable=False, render=False)
                    mapper = actor.GetMapper()
                    mapper.SetResolveCoincidentTopologyToPolygonOffset()
                    mapper.SetRelativeCoincidentTopologyLineOffsetParameters(-6., -6.)
            self.plotter.render()

        def preview(face):
            self.plotter.remove_actor(preview_name, render=False)
            if face is not None and current():
                actor = self.plotter.add_mesh(b123d_to_pro_mesh(face), name=preview_name, color='#f4a62a',
                                              opacity=.65, pickable=False, reset_camera=False, render=False)
                mapper = actor.GetMapper()
                mapper.SetResolveCoincidentTopologyToPolygonOffset()
                mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-5., -5.)
            self.plotter.render()

        unit = manager.document_units
        scale = LENGTH_UNITS[unit]
        labels = [(translate('Edge {index} at ({point})').format(
                    index=i, point=', '.join(f'{value / scale:.5g}' for value in edge.center())), edge, ref)
                  for i, (edge, ref) in enumerate(choices, 1)]
        dialog = ExtendOppositeDialog(candidate, graph.feature_name(surface_id), labels, selected, initial,
                                      unit, show_edges, preview, self.window, translate=translate)
        try:
            if self.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
                return False
            if not current():
                self.report_status(translate('The model changed while editing the surface.'))
                return False
            if dialog.candidate.to_data() == graph.to_data():
                return False
            if manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True) is False:
                return False
        finally:
            dialog.deleteLater()
            for name in (*edge_names, preview_name):
                self.plotter.remove_actor(name, render=False)
            self.plotter.render()
        self.report_status(translate('Both opposite edges extended. The original surface was kept.'))
        return True

    def open_extrusion_round_slot(self, *, surface_id=None, edit_id=None):
        from UI.main.extrusion_round_slot_dialog import open_extrusion_round_slot

        return open_extrusion_round_slot(self,surface_id=surface_id,edit_id=edit_id)

    def open_trim_spline_range(self, *, surface_id=None):
        return self.open_parametric_surface_range(surface_id=surface_id, trim=True)

    def open_extend_spline_edge(self, *, surface_id=None):
        return self.open_parametric_surface_range(surface_id=surface_id)

    def open_polygonal_spline_range(self, *, source_id=None, edit_id=None, continuation=False):
        from UI.main.polygonal_spline_range_dialog import open_polygonal_spline_range
        return open_polygonal_spline_range(self,source_id=source_id,edit_id=edit_id,continuation=continuation)

    def open_parametric_surface_range(self, *, surface_id=None, edit_id=None, trim=False):
        from dataclasses import replace
        from build123d import Compound

        from UI.main.parametric_surface_dialog import ParametricSurfaceDialog
        from UI.model.ModelConverter import b123d_to_pro_mesh
        from UI.model.parametric_surface_extension import (
            GENERATED_SURFACE_RANGE, MULTI_SURFACE_EXTENSION, PRESERVE_SPLINE_RANGE_HOLES, is_generated_surface,
            parametric_extension_edges, parametric_extension_strip, parametric_extension_strips, parametric_trim_edges,
        )

        if not self._direct_model_allowed():
            return False
        manager = self.action_manager
        graph = manager.parametric_graph
        if graph is None or manager.active_component_occurrence is not None:
            return False
        tr = getattr(getattr(self, 'shell_language', None), 'text', lambda text: text)
        current = self._model_edit_baseline(manager, graph)
        editing = graph.feature_step(edit_id) if edit_id is not None else None
        if edit_id is not None:
            if (editing is None or editing.kind not in (TRIM_PARAMETRIC_SURFACE_KIND, EXTEND_PARAMETRIC_SURFACE_KIND)
                    or edit_id not in graph.results):
                return False
            surface_id, trim = editing.input_id, editing.kind == TRIM_PARAMETRIC_SURFACE_KIND
        source = graph.results.get(surface_id)
        actor = getattr(getattr(self, 'surface_body_scene', None), 'actors', {}).get(surface_id)
        if actor is None or not actor.GetVisibility():
            self.report_status(tr('Show the source surface in the Browser before selecting an edge.'))
            return False
        generated=is_generated_surface(source)
        preserve=not generated and bool(getattr(getattr(source,'face',None),'inner_wires',lambda:())())
        try:
            if editing is not None and generated!=editing.parameters.get(GENERATED_SURFACE_RANGE,False):
                raise ValueError('The reviewed native surface support type has changed.')
            if editing is not None and preserve!=editing.parameters.get(PRESERVE_SPLINE_RANGE_HOLES,False):
                raise ValueError('The reviewed native spline hole mode has changed.')
            if trim:
                parametric_trim_edges(source,generated=generated,preserve_holes=preserve)
                choices = ()
            else:
                choices = parametric_extension_edges(source,generated=generated,preserve_holes=preserve)
        except (ValueError, RuntimeError) as error:
            self.report_status(tr(str(error)))
            return False
        kind = TRIM_PARAMETRIC_SURFACE_KIND if trim else EXTEND_PARAMETRIC_SURFACE_KIND
        name = tr(('Trim Native Surface Range' if trim else 'Extend Native Surface Trim Edge') if generated
                  else ('Trim Spline Range' if trim else 'Extend Spline Trim Edge'))

        def still_visible():
            return (current() and manager.active_component_occurrence is None
                    and self.surface_body_scene.actors.get(surface_id) is actor and actor.GetVisibility())

        def build(params):
            if not still_visible():
                raise ValueError('The model changed while editing the surface.')
            if generated:
                params={**params,GENERATED_SURFACE_RANGE:True}
            if preserve:
                params={**params,PRESERVE_SPLINE_RANGE_HOLES:True}
            if editing is None:
                step = Feature.create(name, kind, params, surface_id)
                draft = graph.inserting(len(graph.features), [step])
            else:
                step = replace(editing, parameters=params)
                draft = graph if step == editing else graph.replacing(step)
            result = draft.results.get(step.id)
            if result is None or draft.blocked.keys() - graph.blocked.keys():
                raise ValueError(draft.blocked.get(step.id, 'Could not rebuild the spline surface range.'))
            face = result.face
            if not trim:
                if MULTI_SURFACE_EXTENSION in params:
                    strips = parametric_extension_strips(source, result, params[MULTI_SURFACE_EXTENSION],
                                                         generated=generated, preserve_holes=preserve)
                    face = Compound(strips)
                else:
                    face = parametric_extension_strip(source, result, params['side'],
                                                      generated=generated, preserve_holes=preserve)
            return draft, face

        plotter = manager.plotter
        current_face = current_edge = None
        face_actor = edge_actor = None

        def preview(face, edge):
            nonlocal current_face, current_edge, face_actor, edge_actor
            if (face is not None or edge is not None) and not still_visible():
                face = edge = None
            same_edge = edge == current_edge if isinstance(edge, tuple) and isinstance(current_edge, tuple) else edge is current_edge
            changed = face is not current_face or not same_edge
            if face is not current_face:
                if face_actor is not None:
                    plotter.remove_actor(face_actor, render=False)
                current_face, face_actor = None, None
                if face is not None:
                    face_actor = plotter.add_mesh(b123d_to_pro_mesh(face), name='parametric-surface-range-preview',
                                                  color='#5bd5bc', opacity=.7, pickable=False, reset_camera=False,
                                                  render=False)
                    face_actor.UseBoundsOff()
                    mapper = face_actor.GetMapper()
                    mapper.SetResolveCoincidentTopologyToPolygonOffset()
                    mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-5., -5.)
                    current_face = face
            if not same_edge:
                if edge_actor is not None:
                    plotter.remove_actor(edge_actor, render=False)
                current_edge, edge_actor = None, None
                if edge is not None:
                    parts = edge if isinstance(edge, tuple) else (edge,)
                    mesh = manager.sketch_edge_mesh(parts[0])
                    for item in parts[1:]:
                        mesh = mesh.merge(manager.sketch_edge_mesh(item), merge_points=False)
                    edge_actor = plotter.add_mesh(mesh, name='parametric-surface-edge-preview',
                                                  color='#faa33a', line_width=5., pickable=False, reset_camera=False,
                                                  render=False, lighting=False)
                    edge_actor.UseBoundsOff()
                    current_edge = edge
            if changed:
                plotter.render()

        dialog = None
        try:
            dialog = ParametricSurfaceDialog(self.window, graph.feature_name(surface_id), trim=trim,
                                             state=editing.parameters if editing else {}, choices=choices, build=build,
                                             preview=preview, current=still_visible, units=manager.document_units,
                                             variables=graph.values_for(edit_id), translate=tr,generated=generated)
            accepted = self.exec_viewport_tool(dialog) == QtWidgets.QDialog.Accepted
            preview(None, None)
            if not accepted or dialog.candidate is None:
                return False
            if not still_visible():
                self.report_status(tr('The model changed while editing the surface.'))
                return False
            if dialog.candidate is graph:
                return False
            manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True)
        finally:
            preview(None, None)
            if dialog is not None:
                dialog.deleteLater()
        self.report_status(tr('Spline surface range updated. The original surface was kept.'))
        return True

    def open_extend_sphere(self, *, surface_id):
        from build123d import GeomType

        graph = self.action_manager.parametric_graph
        surface = graph.results.get(surface_id) if graph is not None else None
        if not isinstance(surface, SurfaceBody) or surface.face.geom_type != GeomType.SPHERE:
            translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
            self.report_status(translate('Choose a spherical patch bounded by four open meridian and latitude arcs.'))
            return False
        return self.open_extend_cylinder(surface_id=surface_id)

    def open_extend_cylinder(self, *, surface_id=None, edit_id=None):
        if not self._direct_model_allowed():
            return False
        from UI.model.ModelConverter import b123d_to_pro_mesh
        from build123d import GeomType
        from UI.model.conical_surface_extend import conical_extend_rims, conical_extension_band
        from UI.model.spherical_surface_extend import spherical_extend_edges, spherical_extension_band
        from UI.model.cylindrical_surface_extend import CYLINDER_SECTOR_EXTEND

        manager = self.action_manager
        graph = manager.parametric_graph
        if graph is None:
            return False
        current = self._model_edit_baseline(manager, graph)
        plotter = self.plotter
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        editing = None
        if edit_id is not None:
            editing = next((feature for feature in graph.features
                            if feature.id == edit_id and feature.kind in (CYLINDER_EXTEND_KIND, CONE_EXTEND_KIND, SPHERE_EXTEND_KIND)), None)
            if editing is None or edit_id not in graph.results:
                return False
            surface_id = editing.input_id
        scene = getattr(self, 'surface_body_scene', None)
        actor = scene.actors.get(surface_id) if scene is not None else None
        if actor is None or not actor.GetVisibility():
            self.report_status(translate('Show the source surface in the Browser before selecting an edge.'))
            return False
        surface = graph.results.get(surface_id)
        cone = (editing.kind == CONE_EXTEND_KIND if editing is not None
                else isinstance(surface, SurfaceBody) and surface.face.geom_type == GeomType.CONE)
        sphere = (editing.kind == SPHERE_EXTEND_KIND if editing is not None
                  else isinstance(surface, SurfaceBody) and surface.face.geom_type == GeomType.SPHERE)
        kind = SPHERE_EXTEND_KIND if sphere else CONE_EXTEND_KIND if cone else CYLINDER_EXTEND_KIND
        dialog_type = SphericalExtendDialog if sphere else ConicalExtendDialog if cone else CylindricalExtendDialog
        band = spherical_extension_band if sphere else conical_extension_band if cone else cylindrical_extension_band
        try:
            sector = not (cone or sphere) and (editing.parameters.get(CYLINDER_SECTOR_EXTEND) is True if editing is not None
                                   else isinstance(surface, SurfaceBody) and not cylindrical_rectangle(surface.face)[2])
            rims = (spherical_extend_edges(surface) if sphere else conical_extend_rims(surface) if cone
                    else dict(cylindrical_extend_rims(surface, sector=sector)))
        except (ValueError, RuntimeError) as exc:
            self.report_status(translate(str(exc)))
            return False

        def candidate(rim, distance):
            if not current():
                raise ValueError('The model changed while editing the surface.')
            params = {'rim': rim, 'distance': distance}
            if sector:
                params[CYLINDER_SECTOR_EXTEND] = True
            if editing is not None:
                feature = Feature(editing.id, editing.name, kind, params, surface_id, editing.suppressed)
                result = graph.replacing(feature)
            else:
                feature = Feature.create(translate(dialog_type.title), kind, params, surface_id)
                result = graph.inserting(len(graph.features), [feature])
            return result, band(surface, result.results[feature.id], rim)

        rim_actor, preview_actor = 'extend-cylinder-rim-preview', 'extend-cylinder-band-preview'

        def highlight(rim):
            plotter.remove_actor(rim_actor, render=False)
            if (edge := rims.get(rim)) is not None and current():
                line = pv.lines_from_points(np.asarray([tuple(edge.position_at(t)) for t in np.linspace(0., 1., 181)]))
                highlighted = plotter.add_mesh(line, name=rim_actor, color='#f4a62a', line_width=5.,
                                                   lighting=False, pickable=False, reset_camera=False, render=False)
                mapper = highlighted.GetMapper()
                mapper.SetResolveCoincidentTopologyToPolygonOffset()
                mapper.SetRelativeCoincidentTopologyLineOffsetParameters(-6., -6.)
            plotter.render()

        def preview(face):
            plotter.remove_actor(preview_actor, render=False)
            if face is not None and current():
                plotter.add_mesh(b123d_to_pro_mesh(face), name=preview_actor, color='#f4a62a',
                                      opacity=.72, pickable=False, reset_camera=False, render=False)
            plotter.render()

        scale = LENGTH_UNITS[manager.document_units]
        choices = [(translate('Edge {index} at ({point})' if sphere else 'Rim {index} at ({point})').format(
            index=i + 1, point=', '.join(f'{value / scale:.5g}' for value in
                                         (edge.position_at(.5) if sphere else edge.arc_center))), key)
            for i, (key, edge) in enumerate(rims.items())]
        dialog = dialog_type(candidate, manager.document_units, graph.feature_name(surface_id),
                                         editing.parameters['distance'] if editing else scale, self.window,
                                         choices=choices, selected=editing.parameters['rim'] if editing else None,
                                         highlight=highlight, preview=preview, translate=translate)
        try:
            if self.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
                return False
            if not current():
                self.report_status(translate('The model changed while editing the surface.'))
                return False
            if dialog.candidate.to_data() == graph.to_data():
                return False
            manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True)
        finally:
            dialog.deleteLater()
            plotter.remove_actor(preview_actor, render=False)
            highlight(None)
        self.report_status(translate('Exact spherical extension updated. The original surface was kept.' if sphere else
                                     'Exact conical extension updated. The original surface was kept.' if cone else
                                     'Exact cylindrical extension updated. The original surface was kept.'))
        return True

    def open_extend_surface(self, *, surface_id=None, edit_id=None):
        if not self._direct_model_allowed():
            return False
        from build123d import Compound
        from UI.main.offset_surface_dialog import ExtendHingedSurfaceDialog
        from UI.model.ModelConverter import b123d_to_pro_mesh
        from UI.model.hinged_surface_extension import extend_hinged_surface, hinged_surface_choices
        from UI.model.surface_body import rectangular_extension_band

        manager = self.action_manager
        graph = manager.parametric_graph
        if graph is None:
            return False
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        current = self._model_edit_baseline(manager, graph)
        features = graph.features
        editing = None
        if edit_id is not None:
            editing = next((item for item in features if item.id == edit_id and item.kind in (EXTEND_SURFACE_KIND, EXTEND_HINGED_SURFACE_KIND)), None)
            if editing is None or edit_id not in graph.results:
                return False
            surface_id = editing.input_id
        scene = getattr(self, 'surface_body_scene', None)
        source_actor = scene.actors.get(surface_id) if scene is not None else None
        if source_actor is None or not source_actor.GetVisibility():
            self.report_status(translate('Show the source surface in the Browser before selecting an edge.'))
            return False
        source = graph.results.get(surface_id)
        hinged = isinstance(source, SewnSurfaceBody)
        kind = EXTEND_HINGED_SURFACE_KIND if hinged else EXTEND_SURFACE_KIND
        try:
            if editing is not None and editing.kind != kind:
                raise ValueError('The selected hinged sheet edge is no longer available.')
            selected_index = None
            if hinged:
                choices = hinged_surface_choices(source)
                if editing is not None:
                    selected_index = next((i for i, (_, ref) in enumerate(choices) if ref == editing.parameters['edge']), None)
                    if selected_index is None:
                        raise ValueError('The selected hinged sheet edge is no longer available.')
            else:
                choices = tuple(((edge,), ref) for edge, ref in planar_extend_edge_references(source, surface_id))
                if editing is not None:
                    _, selected_index = resolve_planar_extend_edge(source, surface_id, editing.parameters['edge'])
        except (ValueError, RuntimeError) as exc:
            self.report_status(translate(str(exc)))
            return False

        def candidate(edge, distance):
            if not current():
                raise ValueError('The model changed while editing the surface.')
            params = {'edge': edge, 'distance': distance}
            if editing is not None:
                feature = Feature(editing.id, editing.name, kind, params, surface_id, editing.suppressed)
                result = graph.replacing(feature)
            else:
                title = 'Extend Hinged Surface' if hinged else 'Extend Rectangular Surface'
                feature = Feature.create(translate(title), kind, params, surface_id)
                result = graph.inserting(len(features), [feature])
            if hinged:
                from UI.model.expressions import evaluate_expression
                physical = evaluate_expression(str(distance), result.values_for(feature.id), expected='length')
                _, strips = extend_hinged_surface(source, edge, physical)
                band = Compound(strips)
            else:
                band = rectangular_extension_band(source, result.results[feature.id], surface_id, edge)
            return result, band

        edge_actor, band_actor = 'extend-surface-edge-preview', 'extend-surface-band-preview'

        def preview(face):
            self.plotter.remove_actor(band_actor, render=False)
            if face is not None and current():
                self.plotter.add_mesh(b123d_to_pro_mesh(face), name=band_actor, color='#f4a62a',
                                      opacity=.72, pickable=False, reset_camera=False, render=False)
            self.plotter.render()

        def highlight(index):
            self.plotter.remove_actor(edge_actor, render=False)
            if current() and 0 <= index < len(choices):
                primary, *others = choices[index][0]
                line = manager.sketch_edge_mesh(primary)
                for edge in others:
                    line = line.merge(manager.sketch_edge_mesh(edge), merge_points=False)
                actor = self.plotter.add_mesh(line, name=edge_actor, color='#f4a62a', line_width=6., lighting=False,
                                              pickable=False, reset_camera=False, render=False)
                mapper = actor.GetMapper()
                mapper.SetResolveCoincidentTopologyToPolygonOffset()
                mapper.SetRelativeCoincidentTopologyLineOffsetParameters(-6., -6.)
            self.plotter.render()

        scale = LENGTH_UNITS[manager.document_units]
        labels = []
        for i, (edges, ref) in enumerate(choices):
            if hinged:
                label = (translate('Both hinge ends') if ref['side'] == 'both_ends'
                         else translate('Outer edge of {name}').format(name=graph.feature_name(ref['panel'])))
            else:
                label = translate('Edge {index} at ({point})').format(
                    index=i + 1, point=', '.join(f'{value / scale:.5g}' for value in edges[0].center()))
            labels.append((label, ref))
        try:
            dialog_type = ExtendHingedSurfaceDialog if hinged else ExtendSurfaceDialog
            dialog = dialog_type(candidate, manager.document_units, graph.feature_name(surface_id), labels,
                                         selected_index, highlight, editing.parameters['distance'] if editing else 10.,
                                         self.window, preview=preview, translate=translate)
            try:
                if self.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
                    return False
                if not current():
                    self.report_status(translate('The model changed while editing the surface.'))
                    return False
                if dialog.candidate.to_data() == graph.to_data():
                    return False
                manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True)
            finally:
                dialog.deleteLater()
        finally:
            self.plotter.remove_actor(band_actor, render=False)
            highlight(-1)
        self.report_status(translate('Hinged extension updated. The original sheet was kept.' if hinged
                                     else 'Exact rectangular extension updated. The original surface was kept.'))
        return True

    def open_split_trim_surface(self, surface_id):
        if not self._direct_model_allowed():
            return False
        from UI.model.ModelConverter import b123d_to_pro_mesh
        from UI.model.split_surface_trim import choose_split_trim_side

        manager = self.action_manager
        graph = manager.parametric_graph
        if graph is None:
            return False
        plotter = self.plotter
        current = self._model_edit_baseline(manager, graph)
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        try:
            sketch_id, key = self._selected_saved_planar_profile(graph)
            source = graph.results.get(surface_id)
            reference = choose_split_trim_side(source, surface_id, graph.results[sketch_id], key)
            common = {'profiles': [{'sketch_id': sketch_id, 'profile_key': key}], 'side_edge': reference}
            steps = [Feature.create(translate(label), SPLIT_TRIM_SURFACE_KIND, {**common, 'piece': side}, surface_id)
                     for label, side in (('Split Trim Near', 'near'), ('Split Trim Far', 'far'))]
            candidate = graph.inserting(len(graph.features), steps)
        except (ValueError, RuntimeError) as exc:
            self.report_status(translate(str(exc)))
            return False

        names = ('split-trim-near-preview', 'split-trim-far-preview')
        dialog = SplitTrimDialog(graph.feature_name(surface_id), graph.feature_name(sketch_id),
                                 self.window, translate=translate)
        try:
            for name, step, color in zip(names, steps, ('#f4a62a', '#eb76ad')):
                actor = plotter.add_mesh(b123d_to_pro_mesh(candidate.results[step.id].face),
                                              name=name, color=color, opacity=.7, pickable=False,
                                              reset_camera=False, render=False)
                mapper = actor.GetMapper()
                mapper.SetResolveCoincidentTopologyToPolygonOffset()
                mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-6., -6.)
            plotter.render()
            if self.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted:
                return False
            if not current():
                self.report_status(translate('The model changed while editing the surface.'))
                return False
            if manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True) is False:
                return False
        finally:
            dialog.deleteLater()
            for name in names:
                plotter.remove_actor(name, render=False)
            plotter.render()
        self.report_status(translate('Two exact rectangular surfaces were created. The original surface and sketch were kept.'))
        return True

    def open_projected_spline_split(self, *, surface_id=None, edit_id=None):
        from UI.main.split_projected_spline_dialog import open_projected_spline_split

        return open_projected_spline_split(self, surface_id=surface_id, edit_id=edit_id)

    def open_solid_surface_trim(self, *, surface_id=None, edit_id=None):
        from UI.main.solid_surface_trim_dialog import open_solid_surface_trim

        return open_solid_surface_trim(self, surface_id=surface_id, edit_id=edit_id)

    def open_trim_surface(self, *, surface_id=None, edit_id=None):
        if not self._direct_model_allowed():
            return False
        from build123d import GeomType
        from UI.main.trim_surface_dialog import (
            ConcaveSplineTrimDialog, ConicSplineTrimDialog, MixedSplineTrimDialog,
            MultipleConcaveSplineTrimDialog, MultipleSplineTrimDialog, PolynomialSplineTrimDialog,
        )
        from UI.model.ModelConverter import b123d_to_pro_mesh
        from UI.model.surface_body import resolve_closed_planar_profile
        from UI.model.trim_polynomial_spline_concave import has_concave_trim_profile
        from UI.model.trim_polynomial_spline_conic import is_closed_trim_conic
        from UI.model.trim_polynomial_spline_polygon import PRESERVE_SPLINE_TRIM_HOLES, polynomial_trim_profiles

        manager = self.action_manager
        graph = manager.parametric_graph
        if graph is None:
            return False
        plotter = self.plotter
        current = self._model_edit_baseline(manager, graph)
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        features = graph.features
        positions = {item.id: index for index, item in enumerate(features)}
        editing = None
        mode = 'remove'
        if edit_id is not None:
            editing = next((item for item in features if item.id == edit_id
                            and item.kind in (TRIM_SURFACE_KIND, TRIM_POLYNOMIAL_POLYGON_KIND, CONIC_SPLINE_TRIM_KIND, CONCAVE_SPLINE_TRIM_KIND)), None)
            if editing is None or edit_id not in graph.results:
                return False
            surface_id = editing.input_id
            mode = editing.parameters['operation']
        target = graph.results.get(surface_id)
        if not isinstance(target, SurfaceBody):
            self.report_status(translate('Choose one planar surface body from the Browser.'))
            return False
        native = (editing.kind in (TRIM_POLYNOMIAL_POLYGON_KIND, CONIC_SPLINE_TRIM_KIND, CONCAVE_SPLINE_TRIM_KIND) if editing else
                  target.face.geom_type in (GeomType.BEZIER, GeomType.BSPLINE))
        conic = editing is not None and editing.kind == CONIC_SPLINE_TRIM_KIND
        concave = editing is not None and editing.kind == CONCAVE_SPLINE_TRIM_KIND
        preserve = native and (editing.parameters.get(PRESERVE_SPLINE_TRIM_HOLES) is True if editing else
                               bool(target.face.inner_wires()))
        saved = ()
        if editing:
            saved = (polynomial_trim_profiles(editing.parameters) if native
                     else (trim_surface_profile(editing.parameters),))
        try:
            selected = (self._selected_saved_spline_trim_profiles(graph, positions) if native
                        else [self._selected_saved_planar_profile(graph)])
        except ValueError as exc:
            if not editing:
                self.report_status(translate(str(exc)))
                return False
            selected = []
        if editing:
            selected = [item for item in selected if positions[item[0]] < positions[edit_id]]
        if native and editing is None:
            try:
                regions = tuple(resolve_closed_planar_profile(graph.results[sketch], key) for sketch, key in selected)
                conic = any(is_closed_trim_conic(face) for face in regions)
                concave = not conic and has_concave_trim_profile(target, regions, preserve_holes=preserve)
            except ValueError as exc:
                self.report_status(translate(str(exc)))
                return False
        kind = (CONIC_SPLINE_TRIM_KIND if conic else CONCAVE_SPLINE_TRIM_KIND if concave else
                TRIM_POLYNOMIAL_POLYGON_KIND if native else TRIM_SURFACE_KIND)
        active = saved or tuple(selected)
        profiles = tuple(dict.fromkeys((*saved, *selected)))
        multiple = native and (len(active) > 1 or len(selected) > 1)
        if conic:
            dialog_type = MixedSplineTrimDialog if multiple else ConicSplineTrimDialog
        elif concave:
            dialog_type = MultipleConcaveSplineTrimDialog if multiple else ConcaveSplineTrimDialog
        elif native:
            dialog_type = MultipleSplineTrimDialog if multiple else PolynomialSplineTrimDialog
        else:
            dialog_type = TrimSurfaceDialog

        def candidate(profile, operation):
            if not current():
                raise ValueError('The model changed while editing the surface.')
            references = profile if multiple else (profile,)
            params = {'profiles': [{'sketch_id': identity, 'profile_key': key} for identity, key in references],
                      'operation': operation}
            if preserve:
                params[PRESERVE_SPLINE_TRIM_HOLES] = True
            if editing is not None:
                changed = Feature(editing.id, editing.name, kind, params, surface_id, editing.suppressed)
                draft = graph.replacing(changed)
                identity = changed.id
            else:
                step = Feature.create(translate(dialog_type.title), kind, params, surface_id)
                draft = graph.inserting(len(features), [step])
                identity = step.id
            result = draft.results.get(identity)
            if not isinstance(result, SurfaceBody):
                raise ValueError('Choose one planar surface body from the Browser.')
            return draft, result.face

        name = 'planar-trim-result-preview'

        def preview(face):
            plotter.remove_actor(name, render=False)
            if face is not None and current():
                actor = plotter.add_mesh(b123d_to_pro_mesh(face), name=name, color='#f4a62a',
                                         opacity=.72, pickable=False, reset_camera=False, render=False)
                mapper = actor.GetMapper()
                mapper.SetResolveCoincidentTopologyToPolygonOffset()
                mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-6., -6.)
            plotter.render()

        labels = []
        for i, (identity, key) in enumerate(profiles):
            label = features[positions[identity]].name
            if multiple:
                sketch = graph.results[identity]
                region = sketch.profile_keys.index(key)
                if len(sketch.profile_keys) > 1:
                    label += f" · {translate('Region')} {region + 1}"
                labels.append((label, [identity, key], (identity, key) in active))
            else:
                if editing:
                    label += f" ({translate('Current region' if i == 0 else 'Replacement region')})"
                labels.append((label, [identity, key]))
        kwargs = {'preserve_holes': True} if preserve else {}
        dialog = dialog_type(candidate, features[positions[surface_id]].name, labels, mode,
                             self.window, preview=preview, translate=translate, **kwargs)
        try:
            dialog.refresh_preview()
            if self.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
                return False
            if not current():
                self.report_status(translate('The model changed while editing the surface.'))
                return False
            if dialog.candidate.to_data() == graph.to_data():
                return False
            if manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True) is False:
                return False
        finally:
            dialog.deleteLater()
            preview(None)
        message = ('Spline trim copy updated. All original holes were preserved.' if preserve else
                   'Spline trim copy updated. The original surface and sketches were kept.' if multiple else
                   'Spline trim copy updated. The original surface and sketch were kept.' if native else
                   'Planar trim copy updated. The original surface and sketch were kept.')
        self.report_status(translate(message))
        return True

    def open_restore_outer_trim(self, surface_id):
        if not self._direct_model_allowed():
            return False
        from UI.model.ModelConverter import b123d_to_pro_mesh
        from UI.model.restore_outer_trim import restorable_outer_trim_parent
        from UI.model.restore_projected_spline_trim import (
            RESTORE_PROJECTED_SPLINE, can_restore_projected_parent, restore_projected_parent_id,
        )
        from UI.model.restore_spline_domain import RESTORE_NATIVE_SPLINE_DOMAIN,can_restore_spline_domain
        from UI.model.restore_polygonal_spline_domain import (
            RESTORE_HOLED_POLYGONAL_DOMAIN,RESTORE_POLYGONAL_SPLINE_DOMAIN,can_restore_polygonal_domain,
        )

        manager = self.action_manager
        graph = manager.parametric_graph
        if graph is None:
            return False
        plotter = self.plotter
        current = self._model_edit_baseline(manager, graph)
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        trimmed = next((step for step in graph.features if step.id == surface_id and step.id in graph.results), None)
        if trimmed is None:
            return False
        try:
            if can_restore_projected_parent(trimmed, graph):
                ancestor = restore_projected_parent_id(trimmed)
                parameters = {RESTORE_PROJECTED_SPLINE: True, 'ancestor_surface_id': ancestor}
                origin = graph.feature_name(ancestor)
            elif can_restore_spline_domain(graph.results[surface_id]):
                parameters={RESTORE_NATIVE_SPLINE_DOMAIN:True}
                origin=translate('Original finite native spline domain')
            elif can_restore_polygonal_domain(graph.results[surface_id]):
                with_holes=bool(graph.results[surface_id].face.inner_wires())
                marker=RESTORE_HOLED_POLYGONAL_DOMAIN if with_holes else RESTORE_POLYGONAL_SPLINE_DOMAIN
                parameters={marker:True}
                origin=translate('Original finite native spline domain')
            else:
                ancestor=restorable_outer_trim_parent(trimmed)
                parameters={'ancestor_surface_id':ancestor}
                origin=graph.feature_name(ancestor)
            step = Feature.create(translate('Restore Outer Trim as Copy'),RESTORE_OUTER_TRIM_KIND,parameters,surface_id)
            candidate = graph.inserting(len(graph.features), [step])
        except (ValueError, RuntimeError) as exc:
            message = str(exc)
            _step, separator, reason = message.partition(': ')
            localized = translate(reason) if separator else reason
            self.report_status(localized if separator and localized != reason else translate(message))
            return False
        preview = 'restore-outer-trim-preview'
        dialog = RestoreOuterTrimDialog(trimmed.name, origin,
                                        self.window, translate=translate)
        try:
            actor = plotter.add_mesh(b123d_to_pro_mesh(candidate.results[step.id].face), name=preview,
                                          color='#f4a62a', opacity=.72, pickable=False, reset_camera=False, render=False)
            mapper = actor.GetMapper()
            mapper.SetResolveCoincidentTopologyToPolygonOffset()
            mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-6., -6.)
            plotter.render()
            if self.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted:
                return False
            if not current():
                self.report_status(translate('The model changed while editing the surface.'))
                return False
            if manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True) is False:
                return False
        finally:
            dialog.deleteLater()
            plotter.remove_actor(preview, render=True)
        self.report_status(translate('Original finite outer boundary restored as a separate surface.'))
        return True

    def open_selective_untrim(self, surface_id, *, native=False,multi=False):
        if not self._direct_model_allowed():
            return False
        from UI.main.point_patch_dialog import UntrimCircularHoleDialog, UntrimInternalLoopDialog,UntrimInnerLoopsDialog
        from UI.model.ModelConverter import b123d_to_pro_mesh
        from UI.model.native_untrim import NATIVE_UNTRIM,NATIVE_MULTI_UNTRIM,native_untrim_choices,untrim_native_loop,untrim_native_loops
        from UI.model.selective_untrim import SELECTIVE_UNTRIM, circular_untrim_choices, untrim_one_circular_hole

        manager = self.action_manager
        graph = manager.parametric_graph
        tr = getattr(getattr(self, 'shell_language', None), 'text', lambda text: text)
        if graph is None:
            return False
        current = self._model_edit_baseline(manager, graph)
        source = graph.results.get(surface_id)
        native=native or multi
        dialog_type = UntrimInnerLoopsDialog if multi else UntrimInternalLoopDialog if native else UntrimCircularHoleDialog
        operation = NATIVE_UNTRIM if native else SELECTIVE_UNTRIM
        restore = untrim_native_loop if native else untrim_one_circular_hole
        try:
            choices = native_untrim_choices(source) if native else circular_untrim_choices(source)
            if multi and len(choices)<2:
                raise ValueError('Select two to sixteen inner trim loops.')
            if not choices:
                raise ValueError('Select one identifiable internal trim loop.' if native else
                                 'The selected surface has no complete circular internal holes.')
        except (ValueError, RuntimeError) as exc:
            self.report_status(tr(str(exc)))
            return False
        plotter = self.plotter
        scale = LENGTH_UNITS[manager.document_units]
        options = []
        for i, (key, wire) in enumerate(choices):
            if native:
                point = ', '.join(f'{v / scale:.5g}' for v in wire.bounding_box().center())
                label = tr('Loop {index} at ({point})').format(index=i + 1, point=point)
            else:
                point = ', '.join(f'{v / scale:.5g}' for v in key['center'])
                label = tr('Hole {index} at ({point}), radius {radius}').format(
                    index=i + 1, point=point, radius=f'{key["radius"] / scale:.5g}')
            options.append((label, i))

        def candidate(index):
            if not current():
                raise ValueError('The model changed while editing the surface.')
            if multi:
                keys=[choices[i][0] for i in index]
                parameters={'remove':NATIVE_MULTI_UNTRIM,'holes':keys}
                _,regions=untrim_native_loops(source,keys)
                from build123d import Compound
                region=Compound(regions)
            else:
                key=choices[index][0]
                parameters={'remove':operation,'hole':key}
                _,region=restore(source,key)
            step=Feature.create(tr(dialog_type.title),UNTRIM_KIND,parameters,surface_id)
            draft=graph.inserting(len(graph.features),[step])
            return draft, region

        name = 'selective-untrim-filled-region'

        def preview(face, _selection):
            plotter.remove_actor(name, render=False)
            if face is not None and current():
                actor = plotter.add_mesh(b123d_to_pro_mesh(face), name=name, color='#f4a62a',
                                         opacity=.75, pickable=False, reset_camera=False, render=False)
                mapper = actor.GetMapper()
                mapper.SetResolveCoincidentTopologyToPolygonOffset()
                mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-6., -6.)
            plotter.render()

        dialog = dialog_type(candidate, graph.feature_name(surface_id), options,
                                          None, preview, self.window, translate=tr)
        try:
            if self.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
                return False
            if not current():
                self.report_status(tr('The model changed while editing the surface.'))
                return False
            if manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True) is False:
                return False
        finally:
            dialog.deleteLater()
            preview(None, None)
        self.report_status(tr('Restored the selected internal trim loops; the original was kept.' if multi else
                              'Restored one internal trim loop; the original was kept.' if native else
                              'Restored one circular hole as a separate surface; the original was kept.'))
        return True

    def open_native_untrim(self, surface_id):
        return self.open_selective_untrim(surface_id, native=True)

    def untrim_surface_body(self, surface_id):
        if not self._direct_model_allowed():
            return False
        manager = self.action_manager
        graph = manager.parametric_graph
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        if graph is None or surface_id not in graph.results:
            return False
        try:
            holes = planar_internal_trims(graph.results[surface_id])
        except ValueError as exc:
            self.report_status(translate(str(exc)))
            return False
        title = translate('Untrim All Internal Holes')
        message = translate('Create a separate exact surface without its {count} internal trim loop(s)? '
                            'The original surface and the outer boundary will be kept.').format(count=len(holes))
        if QtWidgets.QMessageBox.question(self.window, title, message,
                                          QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                                          QtWidgets.QMessageBox.No) != QtWidgets.QMessageBox.Yes:
            return False
        if manager.parametric_graph is not graph:
            self.report_status(translate('The model changed while editing the surface.'))
            return False
        try:
            step = Feature.create(translate('Untrim/Internal Holes'), UNTRIM_KIND, {'remove': 'all_internal'}, surface_id)
            candidate = graph.inserting(len(graph.features), [step])
            manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True)
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return False
        self.report_status(translate('Untrim created a separate surface. The original was not changed.'))
        return True

    def open_thicken_review(self, *, surface_ids):
        from UI.main.surface_thicken_review_dialog import open_thicken_review

        return open_thicken_review(self, surface_ids=surface_ids)

    def open_thicken_surface(self, *, surface_id=None, edit_id=None):
        if not self._direct_model_allowed():
            return False
        manager = self.action_manager
        graph = manager.parametric_graph
        if graph is None or graph.latest_solid is not manager.current_part:
            return False
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        current = self._model_edit_baseline(manager, graph)
        features = graph.features
        editing = None
        if edit_id is not None:
            editing = next((item for item in features if item.id == edit_id and item.kind in (THICKEN_KIND, ROUND_THICKEN_KIND, TORUS_THICKEN_KIND, 'thicken_freeform_surface', 'thicken_polygonal_native_spline', *CYLINDRICAL_THICKEN_KINDS)), None)
            if editing is None or edit_id not in graph.results:
                return False
            surface_id = editing.input_id
        from build123d import GeomType
        from UI.model.freeform_surface_offset import FREEFORM_SUPPORT_TYPES, freeform_solid_reference
        from UI.model.freeform_surface_thicken import FREEFORM_THICKEN_KIND
        from UI.model.polygonal_spline_thicken import POLYGON_SPLINE_THICKEN_KIND,certified_polygonal_wall
        spline = editing is not None and editing.kind in (FREEFORM_THICKEN_KIND,POLYGON_SPLINE_THICKEN_KIND)
        from UI.model.round_surface_thicken import (round_thicken_feature_source,
                                                    round_thicken_solid_reference)

        direct = editing.parameters if editing is not None else {}
        if editing is None and surface_id is None:
            try:
                from UI.model.toroidal_surface_tools import toroidal_solid_reference
                index = manager.selected_face_id
                faces = graph.latest_solid.faces() if graph.latest_solid is not None else ()
                kind = faces[index].geom_type if type(index) is int and 0 <= index < len(faces) else None
                spline = kind in FREEFORM_SUPPORT_TYPES
                factory = (freeform_solid_reference if spline else toroidal_solid_reference
                           if kind == GeomType.TORUS else round_thicken_solid_reference)
                if spline:
                    try:
                        surface_id,ref = freeform_solid_reference(graph,index)
                    except ValueError:
                        surface_id,ref = freeform_solid_reference(
                            graph,index,certify=lambda face:certified_polygonal_wall(face,preserve_holes=bool(face.inner_wires())))
                else:
                    surface_id, ref = factory(graph, index)
                direct = {'face': ref}
            except (ValueError, RuntimeError) as exc:
                self.report_status(translate(str(exc)))
                return False
        source = next((item for item in features if item.id == surface_id), None)
        if source is None:
            return False
        result = graph.results.get(surface_id)
        if spline or (editing is None and isinstance(result, SurfaceBody) and result.face.geom_type in FREEFORM_SUPPORT_TYPES):
            return self._open_freeform_thicken(graph, source, editing, translate, direct)
        if 'face' in direct:
            try:
                surface = round_thicken_feature_source(graph.results.get(surface_id), surface_id,
                                                       graph.body_names.get(surface_id, ()), direct)
            except (ValueError, RuntimeError) as exc:
                self.report_status(translate(str(exc)))
                return False
            return self._open_radial_thicken(graph, source, editing, translate, round_support=True,
                                             direct_face=(direct['face'], surface))
        if not isinstance(graph.results.get(surface_id), SurfaceBody):
            self.report_status(translate('Thicken requires a planar surface body.'))
            return False

        geometry = graph.results[surface_id].face.geom_type
        round_support = (editing.kind in (ROUND_THICKEN_KIND, TORUS_THICKEN_KIND) if editing else
                         geometry in (GeomType.CONE, GeomType.SPHERE, GeomType.TORUS))
        if (round_support or editing is not None and editing.kind in CYLINDRICAL_THICKEN_KINDS
                or editing is None and geometry == GeomType.CYLINDER):
            return self._open_radial_thicken(graph, source, editing, translate, round_support=round_support)
        settings = (editing.parameters if editing is not None else {
            'base_id': graph.latest_solid_id, 'thickness': LENGTH_UNITS[manager.document_units], 'symmetric': False,
        })

        base_id = settings['base_id']
        target_ids = tuple(graph.body_names.get(base_id, ()))
        base = graph.results.get(base_id)
        bodies = list(base.solids()) if base is not None else []
        labels = self.model_browser._resolved_body_labels(bodies, target_ids) if bodies else {}
        targets = []
        for index, identity in enumerate(target_ids[:len(bodies)]):
            if identity is not None and target_ids.count(identity) == 1:
                default = f"{translate('Body')} {index + 1}"
                custom = labels.get(index, {}).get('name')
                targets.append((identity, f'{custom} ({default})' if custom else default))
        target_body = settings.get('target_body')
        if editing is None and targets:
            selected = self.selected_body_targets()
            if len(selected) == 1 and 0 <= (index := next(iter(selected))) < len(target_ids):
                target_body = target_ids[index]

        def candidate(thickness, symmetric, operation, target):
            params = {'base_id': base_id, 'thickness': thickness, 'symmetric': symmetric}
            if operation == 'cut':
                params.update(operation=operation, target_body=target)
            if editing is not None:
                updated = Feature(editing.id, editing.name, THICKEN_KIND, params, surface_id, editing.suppressed)
                return graph.replacing(updated)
            feature = Feature.create(translate('Thicken Surface'), THICKEN_KIND, params, surface_id)
            return graph.inserting(len(features), [feature])

        dialog = ThickenSurfaceDialog(candidate, manager.document_units, source.name, settings['thickness'],
                                      settings['symmetric'], self.window, translate=translate, targets=targets,
                                      operation=settings.get('operation', 'new_body'), target_body=target_body)
        try:
            if self.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
                return False
            if not current():
                self.report_status(translate('The model changed while editing the surface.'))
                return False
            if dialog.candidate.to_data() == graph.to_data():
                return False
            manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True)
            mode = dialog.operation.currentData()
        finally:
            dialog.deleteLater()
        self.report_status(translate('Thicken cut only the selected solid. The source surface was not changed.'
                                     if mode == 'cut' else
                                     'Thicken updated the separate solid. The source surface was not changed.'))
        return True

    def _open_freeform_thicken(self, graph, source, editing, translate, direct):
        from UI.main.offset_surface_dialog import FreeformThickenDialog,PolygonalSplineThickenDialog
        from UI.model.ModelConverter import b123d_to_pro_mesh
        from UI.model.freeform_surface_offset import certified_offset_source
        from UI.model.freeform_surface_thicken import FREEFORM_THICKEN_KIND, freeform_thicken_source
        from UI.model.polygonal_spline_thicken import (
            POLYGON_SPLINE_THICKEN_KIND,PRESERVE_POLYGON_THICKEN_HOLES,certified_polygonal_wall,
        )

        manager = self.action_manager
        if manager.active_component_occurrence is not None:
            self.report_status(self._component_context_notice())
            return False
        plotter = manager.plotter
        current = self._model_edit_baseline(manager, graph)
        settings = dict(editing.parameters) if editing else {
            **direct, 'base_id': graph.latest_solid_id, 'thickness': LENGTH_UNITS[manager.document_units],
            'symmetric': False,
        }
        try:
            preserve=settings.get(PRESERVE_POLYGON_THICKEN_HOLES) is True
            clean={key:value for key,value in settings.items() if key!=PRESERVE_POLYGON_THICKEN_HOLES} if preserve else settings
            face = freeform_thicken_source(graph.results.get(source.id), source.id,
                                           graph.body_names.get(source.id, ()), clean)
            if editing is not None:
                kind=editing.kind
                certificate=(certified_polygonal_wall(face,preserve_holes=preserve)[0].regular if kind==POLYGON_SPLINE_THICKEN_KIND
                             else certified_offset_source(face))
            else:
                try:
                    certificate=certified_offset_source(face)
                    kind=FREEFORM_THICKEN_KIND
                except ValueError:
                    preserve=bool(face.inner_wires())
                    certificate=certified_polygonal_wall(face,preserve_holes=preserve)[0].regular
                    if preserve:
                        settings[PRESERVE_POLYGON_THICKEN_HOLES]=True
                    kind=POLYGON_SPLINE_THICKEN_KIND
                    settings['thickness']=min(settings['thickness'],.25*certificate.tube_distance)
        except (ValueError, RuntimeError) as error:
            self.report_status(translate(str(error)))
            return False

        def candidate(thickness, symmetric, target):
            if not current() or manager.active_component_occurrence is not None or target is not None:
                raise ValueError('The model changed while editing the surface.')
            params = {**settings, 'thickness': thickness, 'symmetric': symmetric}
            title = 'Thicken Polygonal Spline Surface' if kind==POLYGON_SPLINE_THICKEN_KIND else 'Thicken Spline Surface'
            step=(Feature(editing.id,editing.name,kind,params,source.id,editing.suppressed)
                  if editing else Feature.create(translate(title),kind,params,source.id))
            draft = graph.replacing(step) if editing else graph.inserting(len(graph.features), [step])
            result = draft.results.get(step.id)
            if result is None or not result.solids():
                raise ValueError(draft.blocked.get(step.id, 'The thickened solid could not be rebuilt.'))
            return draft, result.solids()[-1]

        preview_name = 'spline-thicken-preview'

        def preview(body):
            plotter.remove_actor(preview_name, render=False)
            try:
                if body is not None and current():
                    mesh = b123d_to_pro_mesh(body)
                    if mesh.n_cells < 1:
                        raise ValueError('The surface did not produce visible preview geometry.')
                    actor = plotter.add_mesh(mesh, name=preview_name, color='#f4a62a', opacity=.7,
                                             pickable=False, reset_camera=False, render=False)
                    actor.UseBoundsOff()
            finally:
                plotter.render()

        widget=PolygonalSplineThickenDialog if kind==POLYGON_SPLINE_THICKEN_KIND else FreeformThickenDialog
        dialog = widget(candidate, manager.document_units, source.name, settings['thickness'],
                                       self.window, certificate=certificate, preview=preview, translate=translate,
                                       symmetric=settings['symmetric'])
        try:
            if self.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
                return False
            if (not current() or manager.active_component_occurrence is not None or not self._direct_model_allowed()):
                self.report_status(translate('The model changed while editing the surface.'))
                return False
            if dialog.candidate.to_data() == graph.to_data():
                return False
            preview(None)
            if manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True) is False:
                return False
        finally:
            dialog.deleteLater()
            preview(None)
        self.report_status(translate('Thicken updated the separate solid. The source surface was not changed.'))
        return True

    def _open_radial_thicken(self, graph, source, editing, translate, *, round_support, direct_face=None):
        from UI.model.ModelConverter import b123d_to_pro_mesh
        from UI.model.cylindrical_surface_thicken import CYLINDRICAL_SECTOR_THICKEN
        from UI.model.round_surface_thicken import round_thicken_source
        from UI.model.toroidal_surface_tools import toroidal_trim
        from build123d import GeomType

        manager = self.action_manager
        current = self._model_edit_baseline(manager, graph)
        plotter = self.plotter
        try:
            surface = direct_face[1] if direct_face is not None else graph.results[source.id]
            torus = isinstance(surface, SurfaceBody) and surface.face.geom_type == GeomType.TORUS
            if round_support:
                sector = False
                toroidal_trim(surface.face) if torus else round_thicken_source(surface)
            else:
                sector = (editing.parameters.get(CYLINDRICAL_SECTOR_THICKEN) is True if editing is not None
                          else not cylindrical_rectangle(surface.face)[2])
                cylindrical_thicken_source(surface, sector=sector)
        except (ValueError, RuntimeError) as exc:
            self.report_status(translate(str(exc)))
            return False

        base_id = editing.parameters['base_id'] if editing else graph.latest_solid_id
        base = graph.results.get(base_id)
        named_bodies = tuple(graph.body_names.get(base_id, ()))
        bodies = list(base.solids()) if base is not None else []
        labels = self.model_browser._resolved_body_labels(bodies, named_bodies) if bodies else {}
        targets = []
        for index, identity in enumerate(named_bodies[:len(bodies)]):
            if identity is not None and named_bodies.count(identity) == 1:
                default = f"{translate('Body')} {index + 1}"
                custom = labels.get(index, {}).get('name')
                targets.append((identity, f'{custom} ({default})' if custom else default))
        editing_cut = editing is not None and 'target_body' in editing.parameters
        support_label = ('Thicken Toroidal Surface' if torus else 'Thicken Round Surface' if round_support
                         else 'Thicken Cylindrical Surface')

        def candidate(thickness, symmetric, target):
            if not current():
                raise ValueError('The model changed while editing the surface.')
            parameters = {'base_id': base_id, 'thickness': thickness}
            if round_support:
                kind = TORUS_THICKEN_KIND if torus else ROUND_THICKEN_KIND
                parameters['symmetric'] = symmetric
                if direct_face is not None:
                    parameters['face'] = direct_face[0]
                if target is not None:
                    parameters.update(operation='cut', target_body=target)
            else:
                kind = (CYLINDRICAL_THICKEN_CUT_KIND if target is not None else
                        SYMMETRIC_CYLINDRICAL_THICKEN_KIND if symmetric else CYLINDRICAL_THICKEN_KIND)
                if sector:
                    parameters[CYLINDRICAL_SECTOR_THICKEN] = True
                if target is not None:
                    parameters['target_body'] = target
            if editing is not None:
                step = Feature(editing.id, editing.name, kind, parameters,
                               source.id, editing.suppressed)
                result = graph.replacing(step)
            else:
                step = Feature.create(translate(support_label), kind,
                                      parameters, source.id)
                result = graph.inserting(len(graph.features), [step])
            solid = result.results.get(step.id)
            if solid is None:
                raise ValueError(result.blocked.get(step.id, 'The thickened solid could not be rebuilt.'))
            result_bodies = solid.solids()
            preview_index = named_bodies.index(target) if target is not None else -1
            return result, (result_bodies[preview_index], target)

        preview_name = 'round-thicken-preview' if round_support else 'cylindrical-thicken-preview'
        stock_view = None

        def restore_stock_view():
            nonlocal stock_view
            if stock_view is not None:
                mapper, original, subset = stock_view
                if mapper.GetInput() is subset:
                    mapper.SetInputData(original)
                stock_view = None

        def preview(visual):
            nonlocal stock_view
            plotter.remove_actor(preview_name, render=False)
            restore_stock_view()
            if visual is not None and current():
                body, target = visual
                # Replace only the selected body's triangles temporarily so
                # the uncut opaque stock cannot obscure the Boolean result.
                # Preserve the exact current neighbor meshes and color arrays.
                names = tuple(graph.body_names.get(graph.latest_solid_id, ()))
                stock_actor = plotter.actors.get('main_part')
                if target is not None and names.count(target) == 1 and stock_actor is not None:
                    index = names.index(target)
                    unique_faces = set(manager.solid_body_face_ids(index))
                    for other in range(len(names)):
                        if other != index:
                            unique_faces.difference_update(manager.solid_body_face_ids(other))
                    mapper = stock_actor.GetMapper()
                    original = mapper.GetInput()
                    if original is not None:
                        mesh = pv.wrap(original)
                        face_ids = np.asarray(mesh.cell_data.get('face_id', ()))
                        if len(face_ids) == mesh.n_cells and unique_faces:
                            cells = np.flatnonzero(~np.isin(face_ids, tuple(unique_faces)))
                            subset = mesh.extract_cells(cells).extract_surface(algorithm='dataset_surface')
                            mapper.SetInputData(subset)
                            stock_view = mapper, original, subset
                actor = plotter.add_mesh(b123d_to_pro_mesh(body), name=preview_name, color='#f4a62a',
                                         opacity=.7 if target is None else 1.,
                                         pickable=False, reset_camera=False, render=False)
                actor.UseBoundsOff()
            plotter.render()

        initial = editing.parameters['thickness'] if editing is not None else LENGTH_UNITS[manager.document_units]
        dialog_type = ToroidalThickenDialog if torus else RoundThickenDialog if round_support else CylindricalThickenDialog
        symmetric = bool(editing and (editing.parameters.get('symmetric') if round_support
                                      else editing.kind == SYMMETRIC_CYLINDRICAL_THICKEN_KIND))
        dialog = dialog_type(candidate, manager.document_units, source.name, initial, self.window,
                             preview=preview, translate=translate, symmetric=symmetric,
                             targets=targets, cut=editing_cut,
                             target=editing.parameters['target_body'] if editing_cut else None)
        try:
            if self.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
                return False
            if not current():
                self.report_status(translate('The model changed while editing the surface.'))
                return False
            if dialog.candidate.to_data() == graph.to_data():
                return False
            preview(None)
            if manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True) is False:
                return False
            cut = dialog.operation.currentData() == 'cut'
        finally:
            dialog.deleteLater()
            preview(None)
        self.report_status(translate('Thicken cut only the selected solid. The source surface was not changed.' if cut
                                     else 'Thicken updated the separate solid. The source surface was not changed.' if round_support
                                     else 'Thicken created a separate cylindrical sector solid.' if sector
                                     else 'Thicken created a separate tubular solid. The source surface was not changed.'))
        return True

    def show_mesh_properties(self, identity):
        if not self._direct_model_allowed() or (scene := getattr(self, 'mesh_scene', None)) is None:
            return False
        try:
            inspected = scene.inspect(identity)
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return False
        if inspected is None:
            return False
        mesh, report = inspected
        translate = getattr(getattr(self, 'shell_language', None), 'text', None)
        dialog = MeshPropertiesDialog(mesh, report, self.action_manager.document_units, self.window,
                                      translate=translate)
        try:
            self.exec_viewport_tool(dialog)
        finally:
            dialog.deleteLater()
        return True

    def repair_mesh_as_copy(self, identity):
        if not self._direct_model_allowed() or (scene := getattr(self, 'mesh_scene', None)) is None:
            return False
        source = scene.find(identity)
        if source is None:
            return False
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        pose = scene.presentation(identity)
        if pose is not None and pose.issue is not None:
            self.report_status(translate(pose.issue))
            return False
        try:
            cleanup = clean_mesh_copy(source.geometry, face_groups=source.face_groups)
        except ValueError as exc:
            self.report_status(translate(str(exc)))
            return False
        if cleanup.geometry is None:
            self.report_status(translate('Cleanup would leave no triangles. The source was not changed.'))
            return False
        if not cleanup.changed:
            self.report_status(translate('No exact duplicates, degenerate triangles, or unused vertices to remove.'))
            return False
        before = scene.meshes
        used = {mesh.name.casefold() for mesh in before}
        suffix = f" · {translate('Cleaned copy')}"
        counter = 1
        while True:
            numbered = suffix if counter == 1 else f'{suffix} {counter}'
            name = source.name[:120 - len(numbered)].rstrip() + numbered
            if name.casefold() not in used:
                break
            counter += 1
        copy = MeshBody(uuid4().hex, name, cleanup.geometry, visible=False, face_groups=cleanup.face_groups, attachment=source.attachment)
        try:
            mesh_document((*before, copy))
        except ValueError as exc:
            self.report_status(str(exc))
            return False
        dialog = MeshRepairDialog(source, cleanup, self.window, translate=translate)
        try:
            if self.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted:
                return False
        finally:
            dialog.deleteLater()
        if self.mesh_scene is not scene or scene.meshes is not before or scene.presentation(identity) != pose:
            self.report_status(translate('The mesh collection changed. No cleaned copy was created.'))
            return False
        try:
            publish_mesh_collection(self, scene, before, (*before, copy), display=self.plotter.render,
                                    append_only=True, label='Repair Mesh as Copy')
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return False
        if (documents := getattr(self, 'documents', None)) is not None:
            documents.refresh()
        self.report_status(translate('Cleaned copy added under Mesh Bodies. The source was not changed.'))
        return True

    def choose_document_units(self):
        manager = self.action_manager
        units = list(LENGTH_UNITS)
        unit, ok = self.panel_inputs.getItem(self.window, 'Document Units', 'Length', units,
                                             units.index(manager.document_units), False)
        if ok:
            manager.document_units = unit
            if (palette := getattr(self,'sketch_palette',None)) is not None:
                palette.spatial_editor.refresh_coordinate_units()
            self.report_status(f'Document length unit set to {unit}.')

    def invert_view_selection(self):
        manager = self.action_manager
        if not manager.scene_selection_enabled():
            return
        renderer = self.plotter.renderer
        width, height = self.plotter.ren_win.GetSize()
        x0, y0, x1, y1 = renderer.GetViewport()
        start = (round(width * x0), round(height * y0))
        end = (round(width * x1) - 1, round(height * y1) - 1)
        if end[0] > start[0] and end[1] > start[1]:
            # Apply the same active filters, Select Through and pane as an
            # explicit full-pane crossing box with Ctrl, without moving the view.
            manager.select_scene_rectangle(start, end, crossing=True, extend=True, toggle=True)

    def edit_selection_filters(self):
        manager = self.action_manager
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        dialog = QtWidgets.QDialog(self.window)
        dialog.setWindowTitle(translate('Selection Filters'))
        layout = QtWidgets.QVBoxLayout(dialog)
        controls = {}
        filters = [('face', 'Solid faces'), ('edge', 'Solid edges'), ('vertex', 'Solid vertices'),
                   ('profile', 'Sketch profiles'), ('curve', 'Sketch curves'), ('text', 'Sketch text'),
                   ('point', 'Sketch points'), ('constraint', 'Sketch dimensions and constraints'),
                   ('work_geometry', 'Work Geometry'), ('plane', 'Origin planes and coordinate frames'),
                   ('body', 'Whole bodies')]
        for kind, label in filters:
            widget = WorkGeometryFilterCheckBox if kind == 'work_geometry' else QtWidgets.QCheckBox
            control = widget(translate(label))
            control.setObjectName(f'selectionFilter_{kind}')
            control.setChecked(kind in manager.scene_filters)
            layout.addWidget(control)
            controls[kind] = control
        work = controls['work_geometry']
        if 'work_geometry' in manager.scene_filters and manager.scene_work_geometry_types != WORK_GEOMETRY_TYPES:
            work.setTristate(True)
            work.setCheckState(QtCore.Qt.PartiallyChecked)
            work.setToolTip(translate('Your previous work geometry filters are kept until you change this setting.'))
        through = QtWidgets.QCheckBox(translate('Select through the model'))
        through.setChecked(manager.selection_through)
        layout.addWidget(through)
        priority = QtWidgets.QComboBox()
        priority.setAccessibleName(translate('Selection priority'))
        for key, label in (('auto', 'Automatic'), ('component', 'Components'), ('body', 'Bodies'),
                           ('face', 'Faces'), ('edge', 'Edges'), ('vertex', 'Vertices')):
            priority.addItem(translate(label), key)
        component_help = translate('Components picks assigned bodies only. Switch to Bodies to select unassigned solids.')
        priority.setItemData(priority.findData('component'), component_help, QtCore.Qt.ToolTipRole)
        priority.setToolTip(component_help)
        priority.setCurrentIndex(priority.findData(manager.scene_priority))
        layout.addWidget(QtWidgets.QLabel(translate('Selection priority')))
        layout.addWidget(priority)
        selection_shape = QtWidgets.QComboBox()
        selection_shape.setAccessibleName(translate('Selection region'))
        selection_shape.addItem(translate('Rectangle'), 'window')
        selection_shape.addItem(translate('Freeform lasso'), 'lasso')
        selection_shape.addItem(translate('Paint'), 'paint')
        selection_shape.setCurrentIndex(selection_shape.findData(manager.selection_shape))
        layout.addWidget(QtWidgets.QLabel(translate('Selection region')))
        layout.addWidget(selection_shape)
        defaults = QtWidgets.QPushButton(translate('Select all'))
        def all_filters():
            work.setTristate(False)
            for control in controls.values():
                control.setChecked(True)
        defaults.clicked.connect(all_filters)
        layout.addWidget(defaults)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        buttons.button(QtWidgets.QDialogButtonBox.Ok).setText(translate('OK'))
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText(translate('Cancel'))
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if self.panel_inputs.exec_dialog(dialog) == QtWidgets.QDialog.Accepted:
            manager.scene_filters = {kind for kind, control in controls.items() if control.isChecked()}
            work_state = work.checkState()
            if work_state == QtCore.Qt.Checked:
                manager.scene_work_geometry_types = WORK_GEOMETRY_TYPES
            elif work_state == QtCore.Qt.Unchecked:
                manager.scene_work_geometry_types = frozenset()
            manager.selection_through = through.isChecked()
            manager.scene_priority = priority.currentData()
            manager.selection_shape = selection_shape.currentData()
            if hasattr(self, 'settings'):
                save_scene_filter_state(self.settings, manager.scene_filters, manager.scene_work_geometry_types)
                self.settings.setValue('selection/priority', manager.scene_priority)
                self.settings.setValue('selection/shape', manager.selection_shape)
                self.settings.setValue('preferences/select_through', manager.selection_through)
                self.preferences['select_through'] = manager.selection_through
            manager.clear_scene_hover()

    def open_isocurve_analysis(self, *, surface_id=None):
        if not self._direct_model_allowed():
            return False
        manager = self.action_manager
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        surface = actor = name = None
        if surface_id is not None:
            graph = manager.parametric_graph
            result = graph.results.get(surface_id) if graph is not None else None
            scene = getattr(self, 'surface_body_scene', None)
            actor = scene.actors.get(surface_id) if scene is not None else None
            if not isinstance(result, SurfaceBody) or actor is None or not actor.GetVisibility():
                self.report_status(translate('Show the source surface in the Browser before inspecting it.'))
                return False
            surface, name = result.face, graph.feature_name(surface_id)
        elif manager.current_part is None:
            self.report_status(translate('Open a solid model or start Isocurve Analysis from a surface in the Browser.'))
            return False
        dialog = IsocurveDialog(self, surface=surface, source_actor=actor, name=name, translate=translate)
        self.show_scene_operation(dialog, dialog.windowTitle())
        dialog.activate()
        return True

    def inspect_solid_analysis(self, mode):
        if mode == 'section':
            return self.section_analysis.open()
        if mode == 'mass':
            return self.mass_analysis.open()
        if mode == 'isocurve':
            return self.open_isocurve_analysis()
        if mode in ('draft', 'zebra', 'curvature', 'comb', 'environment'):
            return self.surface_analysis.open(mode)
        if mode != 'interference':
            return False
        manager = self.action_manager
        if not self._direct_model_allowed() or manager.current_part is None:
            self.report_status('Open a solid model and finish the active operation before using Interference.')
            return False
        if getattr(manager, 'viewport_navigation_mode', None):
            self.set_navigation_mode(None)
        translate = getattr(getattr(self, 'shell_language', None), 'text', None)
        dialog = InterferenceDialog(self, self.window, translate=translate)
        self.show_scene_operation(dialog, 'Interference')
        dialog.activate()
        self.plotter.setFocus()
        return True

    def export_dxf(self):
        return save_sketch_dxf_command(self)

    def save_sketch_dxf(self, feature_id, *, history_preview=None):
        return save_sketch_dxf_command(self, feature_id, history_preview=history_preview)

    def insert_svg(self):
        from UI.main.insert_svg_dialog import insert_svg_command
        insert_svg_command(self)

    def import_dxf(self):
        from UI.main.sketch_import_preview import VectorImportPreview, vector_import_busy
        from UI.model.sketch_import_placement import selected_face_support, support_for_commit
        manager = self.action_manager
        if vector_import_busy(manager) or getattr(self, 'timeline_preview', None) is not None:
            self.report_status('Finish the active operation before importing DXF.')
            return
        graph = manager.parametric_graph
        if graph is None and manager.current_part is not None:
            self.report_status('Convert the snapshot model to parametric before importing a DXF sketch.')
            return
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self.window, 'Import Sketch DXF', '', 'DXF drawing (*.dxf)')
        if not path:
            return
        try:
            import ezdxf
            from UI.main.sketch_dxf_import_dialog import SketchDXFImportDialog
            drawing = ezdxf.readfile(path)
            features = list(graph.features) if graph is not None else []
            planes = [feature for feature in features if feature.kind == 'datum_plane' and feature.id in graph.results]
            translate = getattr(getattr(self, 'shell_language', None), 'text', None)
            face = selected_face_support(manager, 'DXF Face Plane')
            dialog = SketchDXFImportDialog(drawing, manager.document_units, planes, self.window,
                                           translate=translate, face=face)

            def source_key():
                return dialog.units.currentData(), dialog.selected_layers(), dialog.separate.isChecked()

            def read_source(key):
                unit, layers, separate = key
                source = import_sketch_dxf(drawing, LENGTH_UNITS[manager.document_units],
                                           source_unit=unit, layers=layers, separate_layers=separate)
                return source if separate else ((None, source),)

            preview = None
            try:
                preview = VectorImportPreview(self, dialog, graph, dialog.selection, source_key, read_source,
                                              translate=translate)
                dialog.units.currentIndexChanged.connect(preview.queue)
                dialog.layers.itemChanged.connect(preview.queue)
                dialog.separate.toggled.connect(preview.queue)
                preview.begin()
                if self.panel_inputs.exec_dialog(dialog) != QtWidgets.QDialog.Accepted:
                    return
                groups = preview.approved()
                selection = dialog.selection()
            finally:
                if preview is not None:
                    preview.close()
                dialog.deleteLater()
            plane_id, additions = support_for_commit(selection, 'DXF Plane')
            stem = Path(path).stem
            sketches = [Feature.create((stem if layer is None else f'{stem[:70]} - {layer}')[:128],
                                       'planar_sketch', params, plane_id) for layer, params in groups]
            additions.extend(sketches)
            candidate = graph.inserting(len(features), additions) if graph is not None else FeatureGraph(additions)
            manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True)
            if graph is None:
                manager.graph_undo.append(FeatureGraph().to_data())
            for sketch in sketches:
                manager.show_parametric_profiles(sketch.id, append=True)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self.window, 'Import Sketch DXF', str(exc))

    def animate_assembly(self):
        from UI.main.assembly_animation import animate_assembly
        return animate_assembly(self)

    def open_position_presets(self, identity=None):
        from UI.main.assembly_pose_preset_dialog import open_position_presets
        return open_position_presets(self, identity)

    def open_tangent_relationship(self, *, edit_id=None, follower_id=None):
        from UI.main.tangent_relationship_dialog import open_tangent_relationship

        return open_tangent_relationship(self, edit_id=edit_id, follower_id=follower_id)

    def open_tangent_drive(self, identity):
        from UI.main.tangent_drive_dialog import open_tangent_drive

        return open_tangent_drive(self, identity)

    def open_motion_link(self, identity=None):
        from UI.main.motion_link_dialog import open_motion_link
        return open_motion_link(self, identity)

    def open_contact_settings(self):
        from UI.main.contact_settings_dialog import open_contact_settings

        return open_contact_settings(self)

    def create_rigid_group(self):
        from UI.main.rigid_group_dialog import create_rigid_group
        return create_rigid_group(self)

    def create_ball_joint(self):
        from UI.main.rigid_joint_dialog import create_ball_joint
        return create_ball_joint(self)

    def create_planar_joint(self):
        from UI.main.rigid_joint_dialog import create_planar_joint
        return create_planar_joint(self)

    def create_pin_slot_joint(self):
        from UI.main.rigid_joint_dialog import create_pin_slot_joint
        return create_pin_slot_joint(self)

    def create_cylindrical_joint(self):
        from UI.main.rigid_joint_dialog import create_cylindrical_joint
        return create_cylindrical_joint(self)

    def create_slider_joint(self):
        from UI.main.rigid_joint_dialog import create_slider_joint
        return create_slider_joint(self)

    def create_revolute_joint(self):
        from UI.main.rigid_joint_dialog import create_revolute_joint
        return create_revolute_joint(self)

    def create_as_built_joint(self):
        from UI.main.rigid_joint_dialog import create_as_built_joint
        return create_as_built_joint(self)

    def shortcut_as_built_joint(self):
        if (not self._direct_model_allowed() or self.action_manager.parametric_graph is None
                or self.action_manager.active_component_occurrence is not None):
            return False
        return self.create_as_built_joint()

    def create_rigid_joint(self):
        from UI.main.rigid_joint_dialog import create_rigid_joint
        return create_rigid_joint(self)

    def create_joint_origin(self):
        from UI.main.joint_origin_commands import create_joint_origin
        return create_joint_origin(self)

    def create_joint_face_center(self):
        from UI.main.joint_origin_commands import create_joint_face_center
        return create_joint_face_center(self)

    def create_joint_circle_center(self):
        from UI.main.joint_origin_commands import create_joint_circle_center
        return create_joint_circle_center(self)

    def create_joint_edge_intersection(self):
        from UI.main.joint_origin_commands import create_joint_edge_intersection
        return create_joint_edge_intersection(self)

    def create_joint_between_faces(self):
        from UI.main.joint_origin_commands import create_joint_between_faces
        return create_joint_between_faces(self)

    def create_construction(self, method):
        manager = self.action_manager
        graph = manager.parametric_graph
        if method == 'angle':
            return self.open_plane_at_angle()
        if graph is None:
            self.report_status('Use a parametric model for associative construction geometry.')
            return
        if method == 'tangent':
            self.create_tangent_plane(graph)
            return
        if method == 'two_edges':
            self.create_plane_through_two_edges(graph)
            return
        if method == 'perpendicular_plane':
            self.create_perpendicular_plane(graph)
            return
        if method == 'point_edge_plane':
            self.create_point_at_edge_and_plane(graph)
            return
        if method == 'point_center':
            self.create_point_at_center(graph)
            return
        if method == 'point_three_planes':
            self.create_point_through_three_planes(graph)
            return
        if method == 'point_two_edges':
            self.create_point_through_two_edges(graph)
            return
        if method == 'axis_normal_through_point':
            self.create_axis_normal_through_point(graph)
            return
        from UI.model.surface_construction_axis import (
            SURFACE_CENTER_AXIS, SURFACE_CURVED_FACE, SURFACE_MIDPLANE, SURFACE_PLANE, SURFACE_TWO_PLANES_AXIS,
        )
        from UI.model.construction_geometry import selected_construction_references
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        try:
            if method in ('axis_two_planes', 'midplane') and (
                    manager.interaction_locked or manager.pending_sketch or manager.sketch_editing or manager.selecting_sketch_plane):
                return
            use_surfaces = (method in ('axis_two_planes', 'midplane')
                            and manager.active_component_occurrence is None)
            points, planes, axes = selected_construction_references(
                manager, body_local_planes=method in ('axis_two_planes', 'midplane'),
                body_local_axes=method == 'axis_from_geometry', independent_planar_surfaces=use_surfaces,
                independent_center_axes=method == 'axis_from_geometry')
            settings = {
                'three_points': ('Plane Through Three Points', 'datum_plane', points, 3,
                                 'Select three sketch points or vertices in the scene.'),
                'midplane': ('Midplane', 'datum_plane', planes, 2,
                             'Ctrl-click two parallel surfaces, faces or reference planes.'),
                'two_points': ('Axis Through Two Points', 'datum_axis', points, 2, 'Select two sketch points or vertices in the scene.'),
                'axis_two_planes': ('Axis Through Two Planes', 'datum_axis', planes, 2,
                                    'Select two reference planes or planar model faces.'),
                'axis_from_geometry': ('Construction Axis', 'datum_axis', axes, 1,
                                       'Select one straight edge or one cylindrical, conical or toroidal face.'),
                'point': ('Construction Point', 'datum_point', points, 1, 'Select a sketch point or vertex in the scene.'),
            }
            title, kind, refs, count, prompt = settings[method]
            if len(refs) != count:
                raise ValueError(prompt if method == 'midplane' else f'{prompt} Use Ctrl to add to your selection.')
            if any(ref['kind'] == SURFACE_PLANE for ref in refs):
                if method == 'axis_two_planes':
                    method = SURFACE_TWO_PLANES_AXIS
                elif method == 'midplane':
                    method = SURFACE_MIDPLANE
                    # Keep an actual surface frame as the tangential origin of linked sketches.
                    refs = sorted(refs, key=lambda ref: ref['kind'] != SURFACE_PLANE)
            if method == 'axis_from_geometry' and refs[0]['kind'] == SURFACE_CURVED_FACE:
                method = SURFACE_CENTER_AXIS
            params = {'method': method, 'references': refs[:]}
            if method in ('midplane', SURFACE_MIDPLANE):
                from UI.model.construction_geometry import build_construction

                build_construction(kind, params, graph.results, graph.body_names, float)
            feature = Feature.create(title, kind, params)
            self.add_construction_feature(feature)
        except (ValueError, RuntimeError) as exc:
            self.report_status(translate(str(exc)))

    def create_axis_normal_through_point(self, graph):
        manager = self.action_manager
        if manager.interaction_locked or manager.pending_sketch or manager.sketch_editing or manager.selecting_sketch_plane:
            return
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        try:
            from UI.model.construction_geometry import (
                AXIS_NORMAL_CONE_TORUS, AXIS_NORMAL_CURVED, AXIS_NORMAL_SPLINE,
                CONE_TORUS_NORMAL_FACES, LEGACY_CURVED_NORMAL_FACES, SPLINE_NORMAL_FACES,
                build_construction, selected_construction_references,
            )
            from UI.model.surface_construction_axis import (
                SURFACE_CURVED_FACE, SURFACE_CURVED_NORMAL_AXIS, SURFACE_NORMAL_AXIS, SURFACE_PLANE,
            )
            from UI.model.operation_geometry import resolve_operation_geometry

            points, planes, _ = selected_construction_references(manager, body_local_planes=True,
                                                                  body_local_vertices=True, curved_normal_faces=True, independent_planar_surfaces=True)
            points = [ref for ref in points if ref['kind'] in ('vertex', 'datum_point')]
            if len(points) != 1 or len(planes) != 1:
                raise ValueError('Ctrl-click one face or reference plane and one model vertex or construction point.')
            support = planes[0]
            method = 'axis_normal_through_point'
            if support['kind'] == SURFACE_PLANE:
                method = SURFACE_NORMAL_AXIS
            elif support['kind'] == SURFACE_CURVED_FACE:
                method = SURFACE_CURVED_NORMAL_AXIS
            elif support['kind'] == 'face':
                source_id = support['reference']['feature_id']
                _, face = resolve_operation_geometry(support, graph.results[source_id], source_id,
                                                     graph.body_names.get(source_id))
                if face.geom_type in CONE_TORUS_NORMAL_FACES:
                    method = AXIS_NORMAL_CONE_TORUS
                elif face.geom_type in LEGACY_CURVED_NORMAL_FACES:
                    method = AXIS_NORMAL_CURVED
                elif face.geom_type in SPLINE_NORMAL_FACES:
                    method = AXIS_NORMAL_SPLINE
            params = {'method': method, 'references': [support, points[0]]}
            build_construction('datum_axis', params, graph.results, graph.body_names, float)
            self.add_construction_feature(Feature.create('Axis Perpendicular To Face', 'datum_axis', params))
            self.report_status(translate('The axis passes through the point along the curved face normal.'
                                         if method in (AXIS_NORMAL_CURVED, AXIS_NORMAL_CONE_TORUS, AXIS_NORMAL_SPLINE, SURFACE_CURVED_NORMAL_AXIS) else
                                         'The axis passes through the selected point along the plane normal, even off the face.'))
        except (ValueError, RuntimeError) as exc:
            self.report_status(translate(str(exc)))

    def open_extended_line_point(self, *, editing=None):
        from UI.main.extended_line_point_dialog import ExtendedLinePointDialog

        return self._open_edge_extension(ExtendedLinePointDialog, editing=editing)

    def open_extended_arc_point(self, *, editing=None):
        from UI.main.extended_line_point_dialog import ExtendedArcPointDialog

        return self._open_edge_extension(ExtendedArcPointDialog, editing=editing)

    def _open_edge_extension(self, dialog_class, *, editing=None):
        manager = self.action_manager
        if (manager.active_component_occurrence is not None or manager.interaction_locked or manager.sketch_editing
                or manager.pending_sketch or manager.selecting_sketch_plane):
            return False
        return self.run_construction_panel(dialog_class, editing=editing)

    def create_point_through_two_edges(self, graph):
        from UI.main.sketch_import_preview import vector_import_busy
        from UI.model.finite_edge_point import NeedsReviewedEdgeBranch, finite_edge_point_parameters

        manager = self.action_manager
        if manager.interaction_locked or manager.pending_sketch or manager.sketch_editing or manager.selecting_sketch_plane:
            return
        if vector_import_busy(manager) or getattr(self, 'timeline_preview', None) is not None:
            return
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        try:
            source = graph.latest_solid_id
            shape = graph.results.get(source)
            indices = sorted(manager.selected_edge_indices)
            if shape is None or shape is not manager.current_part:
                raise ValueError('Ctrl-click two model edges with one intersection.')
            if not indices:
                from UI.main.finite_edge_point_dialog import FiniteEdgePointDialog

                return self.run_construction_panel(FiniteEdgePointDialog)
            if len(indices) != 2:
                raise ValueError('Ctrl-click two model edges with one intersection.')
            params, _ = finite_edge_point_parameters(graph, source, shape, indices)
            self.add_construction_feature(Feature.create('Point Through Two Edges', 'datum_point', params))
        except NeedsReviewedEdgeBranch:
            from UI.main.finite_edge_point_dialog import FiniteEdgePointDialog

            return self.run_construction_panel(FiniteEdgePointDialog)
        except (ValueError, RuntimeError) as exc:
            self.report_status(translate(str(exc)))

    def create_point_through_three_planes(self, graph):
        manager = self.action_manager
        if manager.interaction_locked or manager.pending_sketch or manager.sketch_editing or manager.selecting_sketch_plane:
            return
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        try:
            from UI.model.construction_geometry import build_construction, selected_construction_references
            from UI.model.surface_construction_axis import SURFACE_PLANE, SURFACE_THREE_PLANES_POINT

            _, planes, _ = selected_construction_references(
                manager, body_local_planes=True, independent_planar_surfaces=manager.active_component_occurrence is None)
            if len(planes) != 3:
                raise ValueError('Ctrl-click three planar surfaces, model faces or reference planes.')
            method = SURFACE_THREE_PLANES_POINT if any(ref['kind'] == SURFACE_PLANE for ref in planes) else 'point_three_planes'
            params = {'method': method, 'references': planes}
            build_construction('datum_point', params, graph.results, graph.body_names, float)
            self.add_construction_feature(Feature.create('Point Through Three Planes', 'datum_point', params))
        except (ValueError, RuntimeError) as exc:
            self.report_status(translate(str(exc)))

    def open_point_center(self, *, editing=None):
        from UI.main.point_center_dialog import PointCenterDialog

        return self.run_construction_panel(PointCenterDialog, editing=editing)

    def open_surface_center(self, *, editing=None):
        from UI.main.surface_center_dialog import SurfaceCenterDialog

        return self.run_construction_panel(SurfaceCenterDialog, editing=editing)

    def create_point_at_center(self, graph):
        from UI.model.conic_center_point import POINT_CENTER_PROMPT, review_center_support

        manager = self.action_manager
        if manager.interaction_locked or manager.pending_sketch or manager.sketch_editing or manager.selecting_sketch_plane:
            return False
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        try:
            shape = graph.latest_solid
            if graph is not manager.parametric_graph or shape is not manager.current_part:
                raise ValueError(POINT_CENTER_PROMPT)
            if manager.active_component_occurrence is None and (manager.project_selection.selected_native_surfaces()
                    or shape is None and manager.visible_independent_surface_sources()):
                return self.open_surface_center()
            if shape is None:
                raise ValueError(POINT_CENTER_PROMPT)
            faces = (set(manager.selected_face_ids) | {manager.selected_face_id}) - {-1}
            selection = [('face', i) for i in faces] + [('edge', i) for i in manager.selected_edge_indices]
            if not selection:
                return self.open_point_center()
            if len(selection) != 1:
                raise ValueError(POINT_CENTER_PROMPT)
            review = review_center_support(graph, *selection[0])
            self.add_construction_feature(Feature.create('Point At Center', 'datum_point', review.parameters))
            return True
        except (ValueError, RuntimeError) as exc:
            self.report_status(translate(str(exc)))
            return False

    def create_point_at_edge_and_plane(self, graph):
        manager = self.action_manager
        if manager.interaction_locked or manager.pending_sketch or manager.sketch_editing or manager.selecting_sketch_plane:
            return
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        try:
            from UI.model.construction_geometry import (
                CONIC_POINT_EDGES, POINT_CONIC_PLANE, POINT_SPLINE_PLANE, SPLINE_POINT_EDGES,
                build_construction, plane_from_selection, point_at_edge_and_plane, point_at_native_spline_and_plane,
                selected_construction_references,
            )
            from UI.model.geometry_references import make_reference
            from UI.model.surface_construction_axis import SURFACE_EDGE_PLANE_POINT, SURFACE_PLANE

            source = graph.latest_solid_id
            shape = graph.results.get(source)
            if shape is None or shape is not manager.current_part or len(manager.selected_edge_indices) != 1:
                raise ValueError('Ctrl-click one model edge and one reference plane or planar face.')
            index, = manager.selected_edge_indices
            edges = list(shape.edges())
            _, planes, _ = selected_construction_references(
                manager, body_local_planes=True, independent_planar_surfaces=manager.active_component_occurrence is None)
            if not 0 <= index < len(edges) or len(planes) != 1:
                raise ValueError('Ctrl-click one model edge and one reference plane or planar face.')
            plane_ref, edge = planes[0], edges[index]
            edge_ref = make_reference(source, shape, 'edge', index, graph.body_names.get(source), body_frame=True)
            if plane_ref['kind'] == SURFACE_PLANE:
                params = {'method': SURFACE_EDGE_PLANE_POINT, 'references': [edge_ref, plane_ref],
                          'edge_type': edge.geom_type.name}
                build_construction('datum_point', params, graph.results, graph.body_names, float)
            else:
                plane = plane_from_selection(plane_ref, graph.results, graph.body_names)
                if edge.geom_type in SPLINE_POINT_EDGES:
                    point_at_native_spline_and_plane(edge, plane)
                    method = POINT_SPLINE_PLANE
                else:
                    point_at_edge_and_plane(edge, plane)
                    method = POINT_CONIC_PLANE if edge.geom_type in CONIC_POINT_EDGES else 'point_edge_plane'
                params = {'method': method, 'references': [edge_ref, plane_ref]}
            self.add_construction_feature(Feature.create('Point At Edge and Plane', 'datum_point', params))
        except (ValueError, RuntimeError) as exc:
            self.report_status(translate(str(exc)))

    def create_perpendicular_plane(self, graph):
        from UI.model.construction_geometry import (
            PERPENDICULAR_PLANE_AXIS, build_construction, selected_construction_references,
        )
        from UI.model.surface_construction_axis import SURFACE_PERPENDICULAR_PLANE, SURFACE_PLANE

        manager = self.action_manager
        if graph is not manager.parametric_graph or not self._direct_model_allowed():
            return False
        translate = getattr(getattr(self, 'shell_language', None), 'text', str)
        prompt = 'Ctrl-click a planar support and one straight edge, construction axis, or sketch curve lying in it.'
        try:
            _, planes, axes = selected_construction_references(
                manager, body_local_planes=True, body_local_axes=True,
                independent_planar_surfaces=getattr(manager, 'active_component_occurrence', None) is None)
            if len(planes) != 1 or len(axes) != 1 or axes[0]['kind'] not in ('edge', 'datum_axis', 'sketch_curve'):
                raise ValueError(prompt)
            axis = axes[0]
            via_edge = axis['kind'] == 'edge'
            method = ('perpendicular_plane' if via_edge else PERPENDICULAR_PLANE_AXIS)
            if planes[0]['kind'] == SURFACE_PLANE:
                method = SURFACE_PERPENDICULAR_PLANE
            params = {'method': method, 'references': [planes[0], axis['reference'] if via_edge else axis]}
            build_construction('datum_plane', params, graph.results, graph.body_names, float)
            self.add_construction_feature(Feature.create(translate('Perpendicular Plane'), 'datum_plane', params))
            return True
        except (ValueError, RuntimeError) as exc:
            self.report_status(translate(str(exc)))
            return False

    def create_plane_through_two_edges(self, graph):
        manager = self.action_manager
        if manager.interaction_locked or manager.pending_sketch or manager.sketch_editing or manager.selecting_sketch_plane:
            return
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        try:
            from build123d import GeomType
            from UI.model.geometry_references import make_reference

            source_id = graph.latest_solid_id
            shape = graph.results.get(source_id)
            indices = sorted(manager.selected_edge_indices)
            if shape is None or shape is not manager.current_part or len(indices) != 2:
                raise ValueError('Ctrl-click two straight model edges before starting this command.')
            edges = list(shape.edges())
            if any(not 0 <= index < len(edges) or edges[index].geom_type != GeomType.LINE for index in indices):
                raise ValueError('Select two straight model edges.')
            names = graph.body_names.get(source_id)
            refs = [make_reference(source_id, shape, 'edge', index, names, body_frame=True) for index in indices]
            self.add_construction_feature(Feature.create('Plane Through Two Edges', 'datum_plane',
                                                         {'method': 'two_edges', 'references': refs}))
        except (ValueError, RuntimeError) as exc:
            self.report_status(translate(str(exc)))

    def open_component_datum(self,occurrence=None,*,editing=None):
        from UI.main.component_datum_dialog import ComponentDatumDialog
        from UI.model.component_datum_scope import read_datum_scope

        manager=self.action_manager
        if not self._direct_model_allowed() or manager.parametric_graph is None:
            return False
        if editing is not None:
            scope=read_datum_scope(editing.parameters)
            if scope is None:
                return False
            occurrence=scope[1]
        elif occurrence is None or occurrence!=manager.active_component_occurrence:
            return False
        try:
            dialog=ComponentDatumDialog(self,occurrence,editing=editing)
            self.show_scene_operation(dialog,dialog.windowTitle())
            return True
        except (ValueError,RuntimeError) as exc:
            self.report_status(str(exc))
            return False

    def open_offset_plane(self, *, editing=None):
        from UI.main.offset_plane_dialog import OffsetPlaneDialog

        return self.run_construction_panel(OffsetPlaneDialog, editing=editing)

    def open_plane_at_angle(self, *, editing=None):
        from UI.main.angle_plane_dialog import AnglePlaneDialog

        return self.run_construction_panel(AnglePlaneDialog, editing=editing)

    def open_user_coordinate_system(self, *, editing=None):
        from UI.main.user_coordinate_system_dialog import UserCoordinateSystemDialog

        return self.run_construction_panel(UserCoordinateSystemDialog, editing=editing)

    def run_construction_panel(self, dialog_class, *, editing=None):
        from UI.main.sketch_import_preview import vector_import_busy

        manager = self.action_manager
        if vector_import_busy(manager) or getattr(self, 'timeline_preview', None) is not None:
            self.report_status('Finish the active operation before placing construction geometry.')
            return False
        original = manager.parametric_graph
        if original is None and (manager.current_part is not None or editing is not None):
            return False
        translate = getattr(getattr(self, 'shell_language', None), 'text', None)
        dialog = None
        try:
            dialog = dialog_class(manager, self.window, editing=editing, translate=translate)
            manager.interaction_locked = True
            manager.operation_scene_click = dialog.scene_click
            manager.operation_scene_hover = dialog.scene_move
            manager.operation_scene_release = dialog.scene_release
            dialog.update_preview()
            result = self.panel_inputs.exec_dialog(dialog)
        except (ValueError, KeyError, RuntimeError) as exc:
            self.report_status(str(exc))
            return False
        finally:
            if dialog is not None:
                dialog.clear()
                if manager.operation_scene_click == dialog.scene_click:
                    manager.operation_scene_click = None
                    manager.operation_scene_hover = None
                    manager.operation_scene_release = None
                    manager.interaction_locked = False
                dialog.deleteLater()
                manager.plotter.render()
        if result != QtWidgets.QDialog.Accepted or dialog.candidate is None or manager.parametric_graph is not original:
            return False
        if dialog.candidate.to_data() == dialog.graph.to_data():
            return False
        manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True)
        if original is None:
            manager.graph_undo.append(FeatureGraph().to_data())
        if editing is None:
            manager.set_datum_plane_visible(dialog.feature.id, True)
            manager.timeline_callback()
            manager.plotter.render()
        return True

    def change_datum_display(self, feature_id, mode):
        from dataclasses import replace
        from UI.model.construction_display import DISPLAY_EXTENT

        manager = self.action_manager
        graph = manager.parametric_graph
        if graph is None or feature_id not in graph.results or mode not in ('default', 'extended'):
            return False
        feature = next((item for item in graph.features if item.id == feature_id
                        and item.kind in ('datum_plane', 'datum_axis')), None)
        if feature is None or graph.datum_display_mode(feature_id) == mode:
            return False
        params = dict(feature.parameters)
        if mode == 'default':
            params.pop(DISPLAY_EXTENT, None)
        else:
            params[DISPLAY_EXTENT] = mode
        manager.install_parametric_graph(graph.replacing(replace(feature, parameters=params)),
                                         allow_empty=True, preserve_camera=True)
        return True

    def add_axes_from_user_frame(self, feature_id):
        from UI.model.user_coordinate_system import FRAME_AXIS, USER_FRAME

        manager = self.action_manager
        graph = manager.parametric_graph
        if graph is None or feature_id not in graph.results:
            return False
        features = graph.features
        source = next((item for item in features if item.id == feature_id
                       and item.parameters.get('method') == USER_FRAME), None)
        if source is None:
            return False
        refs = [{'kind': 'plane', 'feature_id': feature_id}]
        existing = {item.parameters.get('axis') for item in features
                    if item.kind == 'datum_axis' and item.parameters.get('method') == FRAME_AXIS
                    and item.parameters.get('references') == refs}
        additions = [Feature.create(f'{source.name} {axis}', 'datum_axis', {
                     'method': FRAME_AXIS, 'axis': axis, 'references': refs}) for axis in 'XYZ' if axis not in existing]
        if not additions:
            return False
        manager.install_parametric_graph(graph.inserting(len(features), additions),
                                         allow_empty=True, preserve_camera=True)
        for axis in additions:
            manager.set_datum_plane_visible(axis.id, True)
        manager.timeline_callback()
        manager.plotter.render()
        return True

    def open_plane_along_path(self, *, editing=None):
        from UI.model.closed_conic_path import PLANE_CLOSED_PATH
        from UI.model.closed_fit_path import PLANE_CLOSED_FIT
        from UI.model.closed_mixed_path import PLANE_CLOSED_MIXED
        from UI.model.closed_solid_path import PLANE_CLOSED_SOLID
        from UI.model.closed_spline_path import PLANE_CLOSED_SPLINE
        from UI.main.plane_along_path_dialog import (
            PlaneAlongClosedFitDialog, PlaneAlongClosedMixedDialog, PlaneAlongClosedSolidDialog, PlaneAlongClosedSplineDialog,
        )

        method = editing.parameters.get('method') if editing else None
        dialog = {PLANE_CLOSED_PATH: PlaneAlongClosedPathDialog,
                  PLANE_CLOSED_FIT: PlaneAlongClosedFitDialog,
                  PLANE_CLOSED_MIXED: PlaneAlongClosedMixedDialog,
                  PLANE_CLOSED_SOLID: PlaneAlongClosedSolidDialog,
                  PLANE_CLOSED_SPLINE: PlaneAlongClosedSplineDialog}.get(method, PlaneAlongPathDialog)
        return self.open_path_datum(dialog, editing=editing)

    def open_point_along_path(self, *, editing=None):
        from UI.model.closed_conic_path import POINT_CLOSED_PATH
        from UI.model.closed_fit_path import POINT_CLOSED_FIT
        from UI.model.closed_mixed_path import POINT_CLOSED_MIXED
        from UI.model.closed_solid_path import POINT_CLOSED_SOLID
        from UI.model.closed_spline_path import POINT_CLOSED_SPLINE
        from UI.main.plane_along_path_dialog import (
            PointAlongClosedFitDialog, PointAlongClosedMixedDialog, PointAlongClosedSolidDialog, PointAlongClosedSplineDialog,
        )

        method = editing.parameters.get('method') if editing else None
        dialog = {POINT_CLOSED_PATH: PointAlongClosedPathDialog,
                  POINT_CLOSED_FIT: PointAlongClosedFitDialog,
                  POINT_CLOSED_MIXED: PointAlongClosedMixedDialog,
                  POINT_CLOSED_SOLID: PointAlongClosedSolidDialog,
                  POINT_CLOSED_SPLINE: PointAlongClosedSplineDialog}.get(method, PointAlongPathDialog)
        return self.open_path_datum(dialog, editing=editing)

    def open_path_datum(self, dialog_class, *, editing=None):
        manager = self.action_manager
        graph = manager.parametric_graph
        if (graph is None or manager.interaction_locked or manager.pending_sketch or manager.sketch_editing
                or manager.selecting_sketch_plane):
            return
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        try:
            refs, extended, chain = (), False, False
            if editing is None:
                from UI.model.closed_conic_path import closed_body_conic_reference,closed_named_conic_reference
                from UI.main.plane_along_path_dialog import (
                    PlaneAlongClosedFitDialog, PlaneAlongClosedSplineDialog,
                    PointAlongClosedFitDialog, PointAlongClosedSplineDialog,
                )
                from UI.model.closed_fit_path import closed_fit_reference
                from UI.model.closed_spline_path import is_closed_spline
                from UI.model.inline_spatial_path import inline_chain_references
                from UI.model.mixed_spatial_path import mixed_spatial_path_references
                from UI.model.plane_along_path import (
                    OLD_PATH_TYPES, path_plane_references, sketch_chain_references, sketch_path_references, solid_chain_references,
                )

                closed_dialog = {PointAlongPathDialog:PointAlongClosedPathDialog,
                                 PlaneAlongPathDialog:PlaneAlongClosedPathDialog}.get(dialog_class)
                spline_dialog = {PointAlongPathDialog: PointAlongClosedSplineDialog,
                                 PlaneAlongPathDialog: PlaneAlongClosedSplineDialog}.get(dialog_class)

                def closed_model(reference, *context):
                    if closed_dialog is None:
                        return None, None
                    if conic := reference(*context):
                        return conic, closed_dialog
                    if spline := reference(*context, accepts=is_closed_spline):
                        return spline, spline_dialog
                    return None, None

                _, sketch_curves = manager.selected_sketch_operation_inputs()
                solid_curves = manager.selected_edge_indices
                fit_ref = None
                inline_count = sum(isinstance(token, str) and token.startswith('inline3d:')
                                   for _, token in sketch_curves)
                inline_chain = inline_count and len(sketch_curves) + len(solid_curves) > 1
                if sketch_curves and not solid_curves and not inline_chain:
                    source_ids = {source for source, _ in sketch_curves}
                    if len(source_ids) == 1:
                        source_id, = source_ids
                        fit_ref = closed_fit_reference(graph.results.get(source_id), source_id,
                                                       [token for _, token in sketch_curves])
                if inline_chain:
                    source_ids = {source for source, _ in sketch_curves}
                    if solid_curves or inline_count != len(sketch_curves) or len(source_ids) != 1:
                        raise ValueError('Select all spans of one 3D polyline without other curves.')
                    source_id, = source_ids
                    selected = [token for _, token in sketch_curves]
                    records = {token.rpartition(':')[0] for token in selected}
                    resolve_selection = inline_chain_references if len(records) == 1 else mixed_spatial_path_references
                    refs = resolve_selection(graph.results.get(source_id), source_id, selected)
                    chain = True
                elif fit_ref is not None:
                    fit_dialog = {PointAlongPathDialog: PointAlongClosedFitDialog,
                                  PlaneAlongPathDialog: PlaneAlongClosedFitDialog}
                    refs, dialog_class = [fit_ref], fit_dialog[dialog_class]
                elif 2 <= len(sketch_curves) <= 64 and not solid_curves:
                    source_ids = {source for source, _ in sketch_curves}
                    if len(source_ids) != 1:
                        raise ValueError('Select all path chain curves in one planar sketch.')
                    source_id, = source_ids
                    from UI.main.plane_along_path_dialog import PlaneAlongClosedMixedDialog, PointAlongClosedMixedDialog
                    from UI.model.closed_mixed_path import closed_mixed_reference

                    selected = [token for _, token in sketch_curves]
                    source = graph.results.get(source_id)
                    cycle = closed_mixed_reference(source, source_id, selected)
                    if cycle is None:
                        refs = sketch_chain_references(source, source_id, selected)
                        chain = True
                    else:
                        mixed_dialog = {PointAlongPathDialog: PointAlongClosedMixedDialog,
                                        PlaneAlongPathDialog: PlaneAlongClosedMixedDialog}
                        refs, dialog_class = [cycle], mixed_dialog[dialog_class]
                elif 2 <= len(solid_curves) <= 64 and not sketch_curves:
                    source_id, shape = graph.latest_solid_id, graph.latest_solid
                    if shape is None or shape is not manager.current_part:
                        raise ValueError('Select a solid path chain in the current model.')
                    from UI.main.plane_along_path_dialog import PlaneAlongClosedSolidDialog, PointAlongClosedSolidDialog
                    from UI.model.closed_solid_path import closed_solid_chain_reference

                    names = graph.body_names.get(source_id)
                    cycle = closed_solid_chain_reference(shape, source_id, names, solid_curves)
                    if cycle is None:
                        refs = solid_chain_references(shape, source_id, names, solid_curves)
                        chain = True
                    else:
                        solid_dialog = {PointAlongPathDialog: PointAlongClosedSolidDialog,
                                        PlaneAlongPathDialog: PlaneAlongClosedSolidDialog}
                        refs, dialog_class = [cycle], solid_dialog[dialog_class]
                elif len(sketch_curves) + len(solid_curves) != 1:
                    raise ValueError('Select one finite curve or a single connected planar chain.')
                elif sketch_curves:
                    source_id, token = sketch_curves[0]
                    sketch = graph.results.get(source_id)
                    closed,selected_dialog = closed_model(closed_named_conic_reference, sketch, source_id, token)
                    if closed is not None:
                        refs,dialog_class = [closed],selected_dialog
                    else:
                        refs,extended = sketch_path_references(sketch,source_id,token),True
                else:
                    source_id, shape = graph.latest_solid_id, graph.latest_solid
                    if shape is None or shape is not manager.current_part:
                        raise ValueError('Select one finite open line, arc, ellipse or spline path.')
                    index, = solid_curves
                    names = graph.body_names.get(source_id)
                    closed,selected_dialog = closed_model(closed_body_conic_reference, shape, source_id, names, index)
                    if closed is not None:
                        refs,dialog_class = [closed],selected_dialog
                    else:
                        refs = path_plane_references(shape,source_id,names,index,extended=True)
                        extended = shape.edges()[index].geom_type not in OLD_PATH_TYPES
            dialog = dialog_class(manager, self.window, references=refs, extended=extended, chain=chain,
                                  editing=editing, translate=translate)
            self.show_scene_operation(dialog, dialog.windowTitle())
        except (ValueError, RuntimeError) as exc:
            self.report_status(translate(str(exc)))

    def create_tangent_plane(self, graph, *, editing=None):
        from UI.main.tangent_plane_dialog import TangentPlaneDialog

        if graph is not self.action_manager.parametric_graph or graph is None:
            return False
        return self.run_construction_panel(TangentPlaneDialog, editing=editing)

    def add_construction_feature(self, feature):
        manager = self.action_manager
        graph = manager.parametric_graph
        manager.install_parametric_graph(graph.inserting(len(graph.features), [feature]),
                                         allow_empty=True, preserve_camera=True)
        manager.set_datum_plane_visible(feature.id, True)
        manager.timeline_callback()
        manager.plotter.render()

    def add_graph_feature(self):
        manager = self.action_manager
        if manager.active_component_occurrence is not None:
            self.report_status(self._component_context_notice())
            return
        if manager.sketch_editing or manager.pending_sketch or manager.selecting_sketch_plane:
            manager.status_callback('Finish or cancel the current sketch before adding a timeline feature.')
            return
        graph = manager.parametric_graph
        if graph is None:
            QtWidgets.QMessageBox.information(self.window, 'Add feature', 'Open or create a parametric model first.')
            return
        kinds = ['primitive', 'datum_plane', 'rectangle_sketch', 'extrude', 'move', 'scale',
                 'mirror', 'rectangular_pattern', 'circular_pattern', 'fillet', 'chamfer', 'shell', 'hole', 'offset',
                 'planar_sketch', 'revolve']
        kind, ok = self.panel_inputs.getItem(self.window, 'Add feature', 'Type:', kinds, 0, False)
        if not ok: return
        templates = {
            'primitive': {'type': 'box', 'dimensions': [10, 10, 10], 'operation': 'new_body'},
            'datum_plane': {'origin': [0, 0, 0], 'normal': [0, 0, 1]},
            'rectangle_sketch': {'width': 10, 'height': 10},
            'extrude': {'distance': 10},
            'revolve': {'angle': 360, 'axis_origin': [0, 0, 0], 'axis_direction': [0, 1, 0]},
            'planar_sketch': {'points': {'a': [0, 0], 'b': [10, 0], 'c': [10, 10], 'd': [0, 10]}, 'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}], 'constraints': []},
            'move': {'translation': [0, 0, 0]}, 'scale': {'factor': 1},
            'mirror': {'plane': 'YZ', 'offset': 0, 'copy': True},
            'rectangular_pattern': {'count_x': 2, 'count_y': 1, 'spacing_x': 20, 'spacing_y': 20},
            'circular_pattern': {'count': 4, 'angle': 360, 'axis': 'Z', 'center': [0, 0, 0]},
            'fillet': {'radius': 1}, 'chamfer': {'distance': 1},
            'shell': {'thickness': -1}, 'hole': {'diameter': 2, 'depth': 5}, 'offset': {'distance': 1},
        }
        candidates = [(feature.name, feature.id) for feature in graph.features if feature.id in graph.results]
        needs_input = kind not in ('primitive', 'datum_plane')
        input_id = None
        if kind == 'primitive':
            # Add a primitive to the latest solid result rather than hiding earlier bodies.
            input_id = next((feature.id for feature in reversed(graph.features)
                             if feature.id in graph.results and hasattr(graph.results[feature.id], 'solids')
                             and graph.results[feature.id].solids()), None)
        if needs_input:
            if not candidates:
                QtWidgets.QMessageBox.warning(self.window, 'Add feature', 'No dependency is available.')
                return
            labels = [f'{name} ({fid[:8]})' for name, fid in candidates]
            selected, ok = self.panel_inputs.getItem(self.window, 'Add feature', 'Input feature:', labels, len(labels) - 1, False)
            if not ok: return
            input_id = candidates[labels.index(selected)][1]
        if kind in ('fillet', 'chamfer', 'shell', 'hole'):
            displayed = next((feature.id for feature in reversed(graph.features)
                              if feature.id in graph.results and hasattr(graph.results[feature.id], 'solids')
                              and graph.results[feature.id].solids()), None)
            if input_id != displayed:
                QtWidgets.QMessageBox.warning(self.window, 'Add feature', 'Select the currently displayed solid as the input feature.')
                return
            try:
                if kind in ('fillet', 'chamfer'):
                    indices = sorted(self.action_manager.selected_edge_indices)
                    if not indices: raise ValueError('Select one or more edges first.')
                    templates[kind]['edges'] = [make_reference(input_id, graph.results[input_id], 'edge', i, graph.body_names.get(input_id)) for i in indices]
                else:
                    face_index = self.action_manager.selected_face_id
                    if face_index < 0: raise ValueError('Select a face first.')
                    templates[kind]['face'] = make_reference(input_id, graph.results[input_id], 'face', face_index, graph.body_names.get(input_id))
            except Exception as exc:
                QtWidgets.QMessageBox.warning(self.window, 'Add feature', str(exc))
                return
        text, ok = self.panel_inputs.getMultiLineText(self.window, 'Add feature', 'Parameters (JSON):',
                                                           json.dumps(templates[kind], indent=2))
        if not ok: return
        try:
            params = json.loads(text)
            if not isinstance(params, dict): raise ValueError('Parameters must be a JSON object.')
            feature = Feature.create(kind, kind, params, input_id)
            data = graph.to_data()
            data['features'].append({'id': feature.id, 'name': feature.name, 'kind': feature.kind,
                'parameters': feature.parameters, 'input_id': feature.input_id, 'suppressed': False})
            self.action_manager.install_parametric_graph(FeatureGraph.from_data(data, previous=graph))
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self.window, 'Add feature', str(exc))

    def require_snapshot_mode(self):
        if self.action_manager.parametric_graph is not None:
            QtWidgets.QMessageBox.information(self.window, 'Parametric model',
                'This command is not yet supported in parametric mode. Edit the existing features in the Timeline.')
            return False
        return True

    def open_pipe(self, *, editing=None):
        manager = self.action_manager
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda text: text)
        if (manager.interaction_locked or manager.sketch_editing or manager.pending_sketch
                or manager.selecting_sketch_plane or manager.parametric_graph is None):
            self.report_status(translate('Finish the parametric sketch or active operation before using Pipe.'))
            return None
        try:
            dialog = PipeDialog(manager, self.window, editing=editing,
                                hidden_body_ids=self.hidden_extrude_body_ids() or (), translate=translate)
            self.show_scene_operation(dialog, dialog.windowTitle())
            return dialog
        except (ValueError, RuntimeError) as exc:
            self.report_status(translate(str(exc)))
            return None

    def open_coil(self, *, editing=None):
        from UI.main.coil_dialog import CoilDialog

        manager = self.action_manager
        if not self._direct_model_allowed():
            self.report_status('Finish or cancel the current operation before opening Coil.')
            return None
        translate = getattr(getattr(self, 'shell_language', None), 'text', None)
        try:
            dialog = CoilDialog(manager, self.window, editing=editing,
                                hidden_body_ids=self.hidden_extrude_body_ids() or (), translate=translate)
            self.show_scene_operation(dialog, dialog.windowTitle())
            return dialog
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return None

    def open_boundary_fill(self, *, editing=None):
        from UI.main.boundary_fill_dialog import BoundaryFillDialog

        manager = self.action_manager
        if not self._direct_model_allowed() or getattr(manager, 'active_component_occurrence', None) is not None:
            self.report_status('Activate Root and finish the active operation before using Boundary Fill.')
            return None
        translate = getattr(getattr(self, 'shell_language', None), 'text', None)
        try:
            dialog = BoundaryFillDialog(manager, self.window, editing=editing,
                                        hidden_body_ids=self.hidden_extrude_body_ids() or (), translate=translate)
            self.show_scene_operation(dialog, dialog.windowTitle())
            return dialog
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return None

    def open_face_edit(self, kind, *, editing=None):
        from UI.main.face_edit_dialog import FaceEditDialog

        manager = self.action_manager
        if not self._direct_model_allowed() or getattr(manager, 'active_component_occurrence', None) is not None:
            self.report_status('Activate Root and finish the current operation before editing faces.')
            return None
        translate = getattr(getattr(self, 'shell_language', None), 'text', None)
        try:
            dialog = FaceEditDialog(manager, kind, self.window, editing=editing,
                                    hidden_body_ids=self.hidden_extrude_body_ids() or (), translate=translate)
            self.show_scene_operation(dialog, dialog.windowTitle())
            return dialog
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return None

    def switch_move_copy_to_faces(self, previous):
        manager = self.action_manager
        if (getattr(self, 'active_operation_dialog', None) is not previous
                or previous.has_pending_body_move()):
            return None
        translate = getattr(getattr(self, 'shell_language', None), 'text', str)
        if manager.current_part is None or manager.parametric_graph is None:
            previous.message.setText(translate('Move Faces needs a parametric solid.'))
            return None
        if manager.active_component_occurrence is not None:
            previous.message.setText(translate('Activate Root and finish the current operation before editing faces.'))
            return None

        graph, shape = manager.parametric_graph, manager.current_part
        previous.reject()
        if (getattr(self, 'active_operation_dialog', None) is not None or not self._direct_model_allowed()
                or self.action_manager is not manager or manager.parametric_graph is not graph
                or manager.current_part is not shape or manager.active_component_occurrence is not None):
            return None
        return self.open_face_edit('move_planar_faces')

    def open_offset_face_sets(self, *, editing=None):
        from UI.main.offset_face_sets_dialog import OffsetFaceSetsDialog

        manager = self.action_manager
        if not self._direct_model_allowed() or getattr(manager, 'active_component_occurrence', None) is not None:
            self.report_status('Activate Root and finish the current operation before editing faces.')
            return None
        try:
            dialog = OffsetFaceSetsDialog(self, self.window, editing=editing)
            self.show_scene_operation(dialog, dialog.windowTitle())
            return dialog
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return None

    def _open_solid_split(self, dialog_class, title):
        manager = self.action_manager
        if not self._direct_model_allowed():
            self.report_status(f'Finish or cancel the current operation before opening {title}.')
            return None
        if manager.current_part is None:
            self.report_status('Create a solid body first.')
            return None
        if dialog_class in (SplitBodyDialog, SplitFaceDialog):
            translate = getattr(getattr(self, 'shell_language', None), 'text', None)
            try:
                dialog = dialog_class(manager, self.window, translate=translate)
            except ValueError as exc:
                self.report_status((translate or str)(str(exc)))
                return None
        else:
            dialog = dialog_class(manager, self.window)
        self.show_scene_operation(dialog, title)
        return dialog

    def open_split_body_command(self):
        return self._open_solid_split(SplitBodyDialog, 'Split Body')

    def open_split_body_by_planes(self, *, editing=None):
        from UI.main.split_body_planes_dialog import open_multi_plane_split

        return open_multi_plane_split(self, editing=editing)

    def open_split_body_mixed(self, *, editing=None):
        from UI.main.split_body_mixed_dialog import MixedSplitBodyDialog

        manager = self.action_manager
        if not self._direct_model_allowed() or getattr(manager, 'active_component_occurrence', None) is not None:
            self.report_status('Activate Root and finish the current operation before editing faces.')
            return None
        try:
            dialog = MixedSplitBodyDialog(self, editing=editing)
            self.show_scene_operation(dialog, dialog.windowTitle())
            return dialog
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return None

    def open_split_face_command(self):
        return self._open_solid_split(SplitFaceDialog, 'Split Face')

    def open_referenced_scale(self, *, editing=None):
        from UI.main.referenced_scale_dialog import ReferencedScaleDialog

        manager = self.action_manager
        if not self._direct_model_allowed() or getattr(manager, 'active_component_occurrence', None) is not None:
            return None
        if manager.parametric_graph is None or manager.current_part is None:
            self.report_status('Create or import a solid body first.')
            return None
        try:
            dialog = ReferencedScaleDialog(self, editing)
            self.show_scene_operation(dialog, dialog.windowTitle())
            return dialog
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return None

    def open_reinforcement(self, kind, *, editing=None):
        from UI.main.reinforcement_dialog import ReinforcementDialog

        manager = self.action_manager
        if not self._direct_model_allowed() or getattr(manager, 'active_component_occurrence', None) is not None:
            self.report_status(f'Activate Root and finish the active operation before using {kind.title()}.')
            return None
        translate = getattr(getattr(self, 'shell_language', None), 'text', None)
        try:
            dialog = ReinforcementDialog(manager, kind, self.window, editing=editing,
                                         hidden_body_ids=self.hidden_extrude_body_ids() or (), translate=translate)
            self.show_scene_operation(dialog, dialog.windowTitle())
            return dialog
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return None

    def show_scene_operation(self, dialog, title):
        """Keep the scene interactive while preventing conflicting model edits."""
        from UI.main.align_edit_dialog import AlignEditDialog
        from UI.main.base_feature_dialog import BaseFeatureDialog
        from UI.main.body_pattern_dialog import BodyPatternDialog
        from UI.main.construction_pattern_dialog import ConstructionPatternDialog
        from UI.main.entity_mirror_dialog import EntityMirrorDialog
        from UI.main.native_emboss_dialog import NativeEmbossDialog
        from UI.main.offset_face_sets_dialog import OffsetFaceSetsDialog
        from UI.main.split_body_mixed_dialog import MixedSplitBodyDialog
        from UI.main.press_pull_radius_dialog import PressPullRadiusDialog
        from UI.main.full_round_edit import FullRoundEditDialog
        from UI.main.referenced_move_edit import ReferencedMoveEditDialog
        from UI.main.referenced_scale_dialog import ReferencedScaleDialog
        from UI.main.face_pattern_dialog import FacePatternDialog
        from UI.main.ordered_feature_pattern_dialog import OrderedFeaturePatternDialog
        from UI.main.boundary_fill_dialog import BoundaryFillDialog
        from UI.main.coil_dialog import CoilDialog
        from UI.main.component_commands import TranslateComponentDialog
        from UI.main.component_position_set import PositionSetDialog
        from UI.main.face_edit_dialog import FaceEditDialog
        from UI.main.joint_origin_commands import JointOriginDirectionDialog
        from UI.main.mesh_group_dialog import CombineFaceGroupsDialog
        from UI.main.mesh_group_inspection_dialog import MeshGroupInspectionDialog
        from UI.main.plastic_screw_boss_dialog import ScrewBossDialog
        from UI.main.reinforcement_dialog import ReinforcementDialog
        from UI.main.component_datum_dialog import ComponentDatumDialog

        active_occurrence = getattr(self.action_manager, 'active_component_occurrence', None)
        history_edit = getattr(dialog, 'history_operation', None)
        owned_profile_history = (type(dialog) is ExtrudeDialog and getattr(history_edit, 'owned_profile_edit', False)
                                 and history_edit.original_graph is self.action_manager.parametric_graph
                                 and history_edit.opening_occurrence == active_occurrence)
        if (active_occurrence is not None and not owned_profile_history
                and not (type(dialog) in (ExtrudeDialog,RevolveDialog) and getattr(dialog,'component_context',None) is not None)
                and not (isinstance(dialog, (PipeDialog, LoftDialog, CoilDialog, SweepDialog)) and dialog.component_occurrence is not None)
                and not isinstance(dialog, (ComponentDatumDialog, PrimitiveDialog, AppearanceDialog, MeasureDialog, SectionDialog, InterferenceDialog, MassDialog,
                                            IsocurveDialog, CombineFaceGroupsDialog, MeshGroupInspectionDialog))):
            dialog.reject()
            dialog.deleteLater()
            self.report_status(self._component_context_notice())
            return
        if isinstance(dialog, ExtrudeDialog) and not isinstance(dialog, ScrewBossDialog):
            dialog.set_document_units(self.action_manager.document_units)
        manager = self.action_manager
        self.active_operation_dialog = dialog
        key = getattr(dialog, 'kind', dialog.windowTitle().removeprefix('Edit ').casefold())
        if getattr(dialog, 'align_command', False):
            key = 'align'
        key = {'rectangular': 'rectangular_pattern', 'circular': 'circular_pattern', 'offset': 'offset_solid',
               'fillet': 'fillet_all', 'chamfer': 'chamfer_all'}.get(key, key)
        action = getattr(self, 'command_actions', {}).get(key)
        if action is not None and action.property('ribbonControl') is not None:
            self.set_ribbon_action(action, dialog)
        manager.interaction_locked = True
        scene_pick = (isinstance(dialog, PositionSetDialog) and hasattr(dialog, 'scene_click'))
        scene_pick = scene_pick or type(dialog) is ExtrudeDialog or isinstance(dialog, (RevolveDialog, SweepDialog, PipeDialog, LoftDialog,
                                                                           CombineDialog, SplitBodyDialog, SplitFaceDialog, CoilDialog))
        scene_pick = scene_pick or (isinstance(dialog, TransformDialog)
                                    and dialog.kind in ('move', 'mirror', 'circular', 'rectangular')
                                    and manager.current_part is not None)
        scene_pick = scene_pick or isinstance(dialog, SolidFeatureDialog) and dialog.kind in ('shell', 'hole', 'fillet_selected')
        scene_pick = scene_pick or isinstance(dialog, (SpatialSketchDialog, CombineFaceGroupsDialog, MeshGroupInspectionDialog, PlaneAlongPathDialog))
        scene_pick = scene_pick or isinstance(dialog, (SolidDetailDialog, PressPullPicker, AppearanceDialog,
                                              MeasureDialog, SectionDialog, InterferenceDialog, MassDialog, SurfaceDialog, IsocurveDialog))
        scene_pick = scene_pick or isinstance(dialog, (ReferenceRepairDialog, ChamferDialog, ShellDialog, DraftDialog,
                                                        JointOriginDirectionDialog, ScrewBossDialog, BoundaryFillDialog,
                                                        FaceEditDialog, AlignEditDialog, ReferencedMoveEditDialog, ReferencedScaleDialog, FacePatternDialog, BodyPatternDialog,
                                                        OrderedFeaturePatternDialog, ConstructionPatternDialog, EntityMirrorDialog,
                                                        NativeEmbossDialog, OffsetFaceSetsDialog, MixedSplitBodyDialog, FullRoundEditDialog))
        if scene_pick:
            manager.operation_scene_click = dialog.scene_click
        fillet_hover = isinstance(dialog, SolidFeatureDialog) and dialog.kind == 'fillet_selected'
        chamfer_hover = isinstance(dialog, ChamferDialog)
        hole_hover = isinstance(dialog, SolidFeatureDialog) and dialog.kind == 'hole'
        if fillet_hover or chamfer_hover or hole_hover:
            manager.clear_scene_hover(render=False)
            manager.operation_scene_hover = (dialog.fillet_scene_hover if fillet_hover else dialog.hole_scene_hover
                                             if hole_hover else dialog.scene_hover)
        self.tool_tabs.setEnabled(False)
        if hasattr(self, 'model_commands'):
            self.model_commands.setEnabled(False)
        for shortcut in self.shortcuts:
            if shortcut is not getattr(self, 'escape_shortcut', None):
                shortcut.setEnabled(False)
        cut_visibility_signal = None
        hole_scope = isinstance(dialog, SolidFeatureDialog) and dialog.kind == 'hole'
        if hole_scope:
            dialog.update_hole_visibility(self.hidden_extrude_body_ids())

        def update_cut_visibility():
            ids = self.hidden_extrude_body_ids()
            if hole_scope:
                dialog.update_hole_visibility(ids)
            elif isinstance(dialog, (SweepDialog, LoftDialog, CoilDialog, BoundaryFillDialog)):
                dialog.update_body_visibility(ids)
            else:
                dialog.update_cut_visibility(ids)

        if hole_scope or isinstance(dialog, (SweepDialog, LoftDialog, CoilDialog, BoundaryFillDialog)) or type(dialog) is ExtrudeDialog and dialog._hidden_cut_ids is not None or isinstance(dialog,RevolveDialog) and dialog.component_review is not None:
            browser = getattr(self, 'model_browser', None)
            cut_visibility_signal = getattr(browser, 'body_visibility_changed', None)
            if cut_visibility_signal is not None:
                cut_visibility_signal.connect(update_cut_visibility)

        def finished(result):
            operation_error = None
            if cut_visibility_signal is not None:
                cut_visibility_signal.disconnect(update_cut_visibility)
            manager.interaction_locked = False
            if scene_pick:
                manager.operation_scene_click = None
            if fillet_hover or chamfer_hover or hole_hover:
                manager.operation_scene_hover = None
            self.tool_tabs.setEnabled(True)
            if hasattr(self, 'model_commands'):
                self.model_commands.setEnabled(True)
            for shortcut in self.shortcuts:
                shortcut.setEnabled(True)
            if result == QtWidgets.QDialog.Accepted and dialog.result_shape is not None:
                try:
                    if (history := getattr(dialog, 'history_operation', None)) is not None:
                        if manager.parametric_graph is not history.original_graph:
                            raise ValueError('The model changed while editing the operation.')
                        if history.owned_profile_edit and manager.active_component_occurrence != history.opening_occurrence:
                            raise ValueError('The modeling context changed. Reopen this extrusion.')
                        candidate = history.rebuild_with(dialog)
                        if candidate is not history.original_graph:
                            prepared = getattr(dialog, 'prepared_display', None)
                            manager.install_parametric_graph(
                                candidate, prepared=prepared, preserve_camera=hasattr(prepared, 'topology'),
                                component_profile_extrude_edit=history.feature.id if history.owned_profile_edit else None)
                    elif isinstance(dialog,ComponentDatumDialog):
                        if manager.parametric_graph is not dialog.graph or dialog.candidate is None:
                            raise ValueError('The modeling context changed. Reopen this construction.')
                        manager.install_parametric_graph(dialog.candidate,preserve_camera=True,component_datum=dialog.feature.id)
                        manager.set_datum_plane_visible(dialog.feature.id,True)
                        manager.timeline_callback()
                    elif isinstance(dialog, PositionSetDialog):
                        if not dialog.preview.available():
                            raise ValueError('The model changed. Reopen the position set.')
                        manager.install_parametric_graph(dialog.candidate, preserve_camera=True)
                    elif isinstance(dialog, TranslateComponentDialog):
                        if not dialog.preview.current():
                            raise ValueError('The model changed. Reopen Translate Component.')
                        manager.install_parametric_graph(dialog.candidate, preserve_camera=True)
                    elif isinstance(dialog, BaseFeatureDialog):
                        if (manager.parametric_graph is not dialog.original_graph
                                or manager.current_part is not dialog.original_solid
                                or manager.active_component_occurrence is not None):
                            raise ValueError('The modeling context changed. Open the Base Feature again.')
                        if dialog.candidate is not dialog.graph:
                            manager.install_parametric_graph(dialog.candidate, allow_empty=True,
                                                             preserve_camera=dialog.original_solid is not None)
                            if dialog.original_graph is None:
                                # The first Base Feature starts an empty, undoable parametric history.
                                manager.graph_undo.append(dialog.graph.to_data())
                    elif isinstance(dialog, ScrewBossDialog):
                        if manager.parametric_graph is not dialog.graph:
                            raise ValueError('The model changed while editing the screw boss.')
                        manager.install_parametric_graph(dialog.candidate, preserve_camera=True)
                    elif isinstance(dialog, FeatureEditor):
                        if manager.parametric_graph is not dialog.graph:
                            raise ValueError('The model changed while editing the operation.')
                        manager.install_parametric_graph(dialog.graph.replacing(dialog.edited), allow_empty=True)
                    elif isinstance(dialog, JointOriginDirectionDialog):
                        if manager.parametric_graph is not dialog.graph:
                            raise ValueError('The model changed while reorienting the Joint Origin.')
                        manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True)
                    elif isinstance(dialog, NativeEmbossDialog):
                        if manager.parametric_graph is not dialog.graph:
                            raise ValueError('The model changed while editing Emboss.')
                        if dialog.candidate is not dialog.graph:
                            manager.install_parametric_graph(dialog.candidate, preserve_camera=True)
                    elif isinstance(dialog, (ConstructionPatternDialog, EntityMirrorDialog)):
                        if manager.parametric_graph is not dialog.graph:
                            raise ValueError('The model changed while editing the selected objects.')
                        if dialog.candidate is not dialog.graph:
                            manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True)
                            for identity in dialog.visible_new_instances():
                                manager.set_datum_plane_visible(identity, True)
                            manager.timeline_callback()
                            manager.plotter.render()
                    elif isinstance(dialog, PlaneAlongPathDialog):
                        if manager.parametric_graph is not dialog.graph:
                            raise ValueError('The model changed while editing the construction datum.')
                        manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True)
                        if dialog.editing is None:
                            manager.set_datum_plane_visible(dialog.feature.id, True)
                            manager.timeline_callback()
                            manager.plotter.render()
                    elif isinstance(dialog, SpatialSketchDialog):
                        if manager.parametric_graph is not dialog.graph:
                            raise ValueError('The model changed while editing the 3D sketch.')
                        manager.install_parametric_graph(dialog.candidate, allow_empty=True)
                        manager.show_parametric_profiles(dialog.sketch_id, append=True)
                    elif isinstance(dialog, ThinChainReviewDialog):
                        if manager.parametric_graph is not dialog.graph:
                            raise ValueError('The model changed. Reopen the operation to review the current chains.')
                        if dialog.finish_sketch:
                            manager.finish_history_sketch(dialog.candidate)
                            self.leave_sketch_workspace()
                        else:
                            manager.install_parametric_graph(dialog.candidate, preserve_camera=True)
                    elif isinstance(dialog, ReferenceRepairDialog) and dialog.finish_sketch:
                        if manager.parametric_graph is not dialog.graph:
                            raise ValueError('The model changed while repairing sketch references.')
                        manager.finish_history_sketch(dialog.candidate)
                        self.leave_sketch_workspace()
                    elif isinstance(dialog, (SolidDetailDialog, ReferenceRepairDialog, FeaturePatternDialog, PathPatternDialog, ShellDialog, DraftDialog)) and dialog.graph is not None:
                        if manager.parametric_graph is not dialog.graph:
                            raise ValueError(f'The model changed. Open {title} again to refresh the selection.')
                        if not isinstance(dialog, PathPatternDialog) or dialog.candidate is not dialog.graph:
                            manager.install_parametric_graph(dialog.candidate, allow_empty=isinstance(dialog, ReferenceRepairDialog))
                    elif isinstance(dialog, PipeDialog):
                        if (manager.parametric_graph is not dialog.graph
                                or manager.active_component_occurrence != dialog.component_occurrence):
                            raise ValueError('The modeling context changed while editing the pipe.')
                        if dialog.candidate is not dialog.graph:
                            manager.install_parametric_graph(
                                dialog.candidate, preserve_camera=True,
                                component_new_body=dialog.component_occurrence is not None)
                    elif isinstance(dialog, (AlignEditDialog, FacePatternDialog, BodyPatternDialog, OrderedFeaturePatternDialog)):
                        if manager.parametric_graph is not dialog.graph:
                            raise ValueError('The model changed while reviewing this operation.')
                        if dialog.candidate is not dialog.graph:
                            manager.install_parametric_graph(dialog.candidate, preserve_camera=True)
                    elif isinstance(dialog, (OffsetFaceSetsDialog, PressPullRadiusDialog, MixedSplitBodyDialog, ReferencedMoveEditDialog, ReferencedScaleDialog, FaceEditDialog, FullRoundEditDialog)):
                        if not dialog.current() or dialog.candidate is None:
                            raise ValueError('The model changed while reviewing the selected operation.')
                        if dialog.candidate is not dialog.graph:
                            manager.install_parametric_graph(dialog.candidate, preserve_camera=True)
                    elif isinstance(dialog, (BoundaryFillDialog, ReinforcementDialog)):
                        if manager.parametric_graph is not dialog.graph:
                            raise ValueError('The model changed while reviewing this operation.')
                        manager.install_parametric_graph(dialog.candidate, preserve_camera=True)
                    elif isinstance(dialog, CoilDialog):
                        if (manager.parametric_graph is not dialog.graph
                                or manager.active_component_occurrence != dialog.component_occurrence):
                            raise ValueError('The modeling context changed while editing the Coil.')
                        manager.install_parametric_graph(dialog.candidate, preserve_camera=True,
                                                         component_new_body=dialog.component_occurrence is not None)
                    elif isinstance(dialog, LoftDialog):
                        if (manager.parametric_graph is not dialog.graph
                                or manager.active_component_occurrence != dialog.component_occurrence):
                            raise ValueError('The modeling context changed while editing the Loft.')
                        if dialog.candidate is not dialog.graph:
                            manager.install_parametric_graph(dialog.candidate, preserve_camera=True,
                                                             component_new_body=dialog.component_occurrence is not None)
                    elif isinstance(dialog, CombineDialog) and dialog.component_occurrence is not None:
                        dialog._require_current_graph()
                        if dialog.candidate is None:
                            raise ValueError('Reopen the reviewed component Combine.')
                        manager.install_parametric_graph(dialog.candidate, preserve_camera=True,
                                                         component_new_body=dialog.opening_occurrence is not None)
                    elif isinstance(dialog, SplitFaceDialog) and dialog.component_occurrence is not None:
                        dialog._require_current()
                        if dialog.candidate is None:
                            raise ValueError('Reopen the reviewed component Split Face.')
                        if dialog.candidate is not dialog.graph:
                            manager.install_parametric_graph(dialog.candidate, preserve_camera=True,
                                                             component_new_body=dialog.opening_occurrence is not None)
                    elif (isinstance(dialog, SweepDialog)
                            or isinstance(dialog, (CombineDialog, SplitFaceDialog)) and dialog.feature_id is not None
                            or isinstance(dialog, CombineDialog) and dialog.new_component.isChecked()):
                        if manager.parametric_graph is not dialog.graph:
                            raise ValueError(f'The model changed. Open {title} again to refresh the selection.')
                        candidate = (dialog.graph.replacing(dialog.edited_feature)
                                     if isinstance(dialog, SweepDialog) and dialog.feature is not None else dialog.candidate)
                        if isinstance(dialog,SweepDialog) and manager.active_component_occurrence!=dialog.component_occurrence:
                            raise ValueError('The modeling context changed while editing the Sweep.')
                        if candidate is not dialog.graph:
                            manager.install_parametric_graph(candidate,
                                component_new_body=isinstance(dialog,SweepDialog) and dialog.component_occurrence is not None)
                    elif isinstance(dialog, PrimitiveDialog) and dialog.graph is not None:
                        if dialog.primitive_candidate is None:
                            manager.commit_component_primitive(dialog.graph, dialog.component_occurrence,
                                                               dialog.kind, *dialog.primitive_parameters())
                        else:
                            if (manager.parametric_graph is not dialog.graph
                                    or manager.current_part is not dialog.graph.latest_solid
                                    or manager.active_component_occurrence != dialog.component_occurrence):
                                raise ValueError('The modeling context changed. Open the primitive command again.')
                            manager.install_parametric_graph(dialog.primitive_candidate,
                                                             preserve_camera=manager.current_part is not None,
                                                             component_new_body=True)
                    elif manager.parametric_graph is not None and type(dialog) is ExtrudeDialog:
                        dialog.commit_extrusion()
                    elif manager.parametric_graph is not None and isinstance(dialog, RevolveDialog):
                        manager.commit_parametric_revolution(dialog.profile_selection(), dialog.current_axis(),
                                                             dialog.effective_angle(), dialog.operation.currentData(),
                                                             **dialog.feature_options())
                    elif isinstance(dialog, SplitBodyDialog) and (
                            dialog.editing is not None or dialog.component_occurrence is not None):
                        if not dialog.is_current() or dialog.candidate is None:
                            raise ValueError('The source model changed. Reopen Split Body.')
                        if dialog.candidate is not dialog.graph:
                            manager.install_parametric_graph(
                                dialog.candidate, preserve_camera=True,
                                component_new_body=dialog.component_occurrence is not None
                                and dialog.opening_occurrence is not None)
                    elif manager.parametric_graph is not None and isinstance(
                            dialog, (TransformDialog, SolidFeatureDialog, ChamferDialog, CombineDialog, SplitBodyDialog, SplitFaceDialog)):
                        from UI.main.parametric_operations import commit_parametric_operation
                        commit_parametric_operation(manager, dialog)
                    else:
                        options = {}
                        if (prepared := getattr(dialog, 'prepared_display', None)) is not None:
                            options['prepared'] = prepared
                            if type(dialog) is ExtrudeDialog and hasattr(prepared, 'topology'):
                                options['preserve_camera'] = True
                        manager.commit_result(dialog.result_shape, dialog.windowTitle(), self.operation_parameters(dialog),
                                              **options)
                except Exception as exc:
                    operation_error = exc
            if type(dialog) in (ExtrudeDialog, RevolveDialog):
                manager.clear_temporary_face_profile()
            self.active_operation_dialog = None
            self.update_tool_state()
            self.operation_panel.hide()
            if isinstance(self.operation_panel, OperationPanel):
                self.operation_panel.return_buttons(dialog)
            self.operation_content.layout().removeWidget(dialog)
            dialog.deleteLater()
            if operation_error is not None and not self.offer_reference_repair(operation_error):
                QtWidgets.QMessageBox.warning(self.window, title, str(operation_error))
        dialog.finished.connect(finished)
        self.show_operation_panel(dialog)
        if isinstance(self.operation_panel, OperationPanel):
            self.operation_panel.host_buttons(dialog)
            self.operation_panel.queue_reposition()
        self.update_tool_state()

    def show_sketch_modifier_panel(self, panel):
        panel.session = self.action_manager.sketch_modifier
        if not panel.property('ownsReviewStatus'):
            panel.set_message(self.window.statusBar().currentMessage())
        self.sketch_modifier_panel = panel
        self.show_operation_panel(panel)
        self.operation_panel.host_buttons(panel)
        self.operation_panel.queue_reposition()
        self.plotter.setFocus()
        self.update_tool_state()

    def sync_cube_navigation(self):
        if (cube := getattr(self, 'navigation_cube', None)) is not None:
            cube.set_rotatable(cube_navigation_allowed(self))

    def run_cube_navigation(self, name, *values):
        # Recheck at the gesture, not only when the last panel repainted.
        if not cube_navigation_allowed(self):
            return False
        return getattr(self.camera_transition, name)(*values)

    def bind_cube_navigation(self):
        cube = self.navigation_cube
        cube.viewRequested.connect(lambda direction: self.run_cube_navigation('orient', direction))
        cube.dragRequested.connect(lambda before, after: self.run_cube_navigation('drag', before, after))
        cube.rollRequested.connect(lambda direction: self.run_cube_navigation('roll', direction))
        cube.faceStepRequested.connect(lambda side: self.run_cube_navigation('step_face', side))
        cube.gestureStarted.connect(self.camera_transition.stop)

    def exec_viewport_tool(self, dialog):
        """Keep viewport tools on the operation panel below the ViewCube."""
        from UI.main.panel_inputs import run_viewport_tool
        return run_viewport_tool(self, dialog)

    def show_operation_panel(self, dialog):
        manager = getattr(self, 'action_manager', None)
        language = getattr(self, 'shell_language', None)
        full_round_controls = getattr(dialog, 'full_round', None)
        if language is not None and full_round_controls is not None:
            full_round_controls.set_language(language.text)
        local_panel = (getattr(dialog, 'kind', None) in ('hole', 'thread', 'fillet_selected', 'chamfer_selected')
                       and language is not None)
        if local_panel:
            dialog.panel_translate = self.shell_language.translate_hole_thread_panel
            dialog.panel_translate(dialog)
        self.operation_title.setText(self.shell_language.text(dialog.windowTitle()) if local_panel else dialog.windowTitle())
        self.operation_title.setChecked(True)
        self.operation_title.setArrowType(QtCore.Qt.DownArrow)
        dialog.setParent(self.operation_content, QtCore.Qt.Widget)
        dialog.setMinimumWidth(0)
        for combo in dialog.findChildren(QtWidgets.QComboBox):
            combo.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(8)
            combo.setMinimumWidth(0)
            combo.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        for number in dialog.findChildren(QtWidgets.QAbstractSpinBox):
            number.setButtonSymbols(QtWidgets.QAbstractSpinBox.NoButtons)
            number.setMinimumWidth(0)
            number.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        self.operation_content.layout().addWidget(dialog)
        self.operation_content.show()
        self.operation_scroll.show()
        self.operation_panel.show()
        dialog.show()
        if manager is not None:
            self.sync_cube_navigation()
        if hasattr(self.operation_panel, 'queue_reposition'):
            self.operation_panel.queue_reposition()

    def get_main_layout(self) -> QtWidgets.QVBoxLayout:
        main_layout = QtWidgets.QVBoxLayout(self.central_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        return main_layout
        
    def _model_edit_baseline(self, manager, graph):
        part = manager.current_part
        tabs = getattr(self, 'documents', None)
        document = getattr(tabs, 'current', None)
        revision = graph.to_data()

        def current():
            return (self.action_manager is manager and manager.parametric_graph is graph
                    and manager.current_part is part and getattr(self, 'documents', None) is tabs
                    and getattr(tabs, 'current', None) is document and graph.to_data() == revision)

        return current

    def add_workspace(self):
        self.add_application_bar()
        workspace_area = QtWidgets.QWidget()
        workspace_row = QtWidgets.QHBoxLayout(workspace_area)
        workspace_row.setContentsMargins(0, 0, 0, 0)
        workspace_row.setSpacing(0)
        self.data_panel = ProjectDataPanel(self)
        self.data_panel_toggle.toggled.connect(self.set_data_panel_visible)
        workspace_row.addWidget(self.data_panel)
        modeling = QtWidgets.QWidget()
        self.modeling_layout = QtWidgets.QVBoxLayout(modeling)
        self.modeling_layout.setContentsMargins(0, 0, 0, 0)
        self.modeling_layout.setSpacing(0)
        workspace_row.addWidget(modeling, 1)
        self.main_layout.addWidget(workspace_area, 1)
        self.tool_tabs = QtWidgets.QTabWidget()
        self.tool_tabs.setDocumentMode(True)
        self.tool_tabs.tabBar().setObjectName('workspaceTabs')
        self.tool_tabs.tabBar().setExpanding(False)
        self.tool_tabs.tabBar().setUsesScrollButtons(True)
        self.tool_tabs.tabBar().setElideMode(QtCore.Qt.ElideNone)
        self._last_design_tab = 'solid'
        self._design_tab_titles = {}
        self.tool_tabs.setFixedHeight(94)
        self.workspace_ribbon = QtWidgets.QFrame(modeling)
        self.workspace_ribbon.setObjectName('workspaceRibbon')
        ribbon_row = QtWidgets.QHBoxLayout(self.workspace_ribbon)
        ribbon_row.setContentsMargins(6, 0, 0, 0)
        ribbon_row.setSpacing(4)
        self.workspace_switcher = QtWidgets.QToolButton(self.workspace_ribbon)
        self.workspace_switcher.setObjectName('workspaceName')
        self.workspace_switcher.setText('DESIGN')
        self.workspace_switcher.setAccessibleName('Design workspace')
        self.workspace_switcher.setToolTip('Active workspace and tabs')
        self.workspace_switcher.setToolButtonStyle(QtCore.Qt.ToolButtonTextOnly)
        self.workspace_switcher.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.workspace_switcher.setFocusPolicy(QtCore.Qt.StrongFocus)
        workspace_menu = QtWidgets.QMenu(self.workspace_switcher)
        workspace_menu.setObjectName('workspacePicker')
        workspace_menu.setStyleSheet("""
            QMenu#workspacePicker { padding: 5px; }
            QMenu#workspacePicker::item {
                padding: 12px 24px 12px 42px;
                margin: 1px;
                border-left: 3px solid transparent;
                font-weight: 600;
            }
            QMenu#workspacePicker::item:checked { border-left-color: palette(highlight); }
            QMenu#workspacePicker::item:selected {
                background: palette(highlight);
                color: palette(highlighted-text);
                border-left-color: palette(highlighted-text);
            }
            QMenu#workspacePicker::icon { padding-left: 7px; }
        """)
        workspace_menu.aboutToShow.connect(self.refresh_workspace_menu)
        self.workspace_switcher.setMenu(workspace_menu)
        ribbon_row.addWidget(self.workspace_switcher, 0, QtCore.Qt.AlignVCenter)
        ribbon_row.addWidget(self.tool_tabs, 1)
        self.workspace_ribbon_row = ribbon_row
        contextual = (('sketch', 'Sketch', self.create_scetch_tab), ('form', 'Form', self.create_form_tab))
        from UI.main.ribbon_shared import populate_shared_panels
        for key, title, builder in (*self.design_ribbon_tabs(), *contextual):
            ribbon = builder()
            populate_shared_panels(self, ribbon.layout(), self._solid_ribbon_commands)
            scroll = QtWidgets.QScrollArea()
            scroll.setObjectName('ribbonScroll')
            scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
            scroll.setWidgetResizable(True)
            scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
            scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
            scroll.setWidget(ribbon)
            scroll.ribbon_overflow = RibbonOverflow(scroll, ribbon)
            scroll.ribbon_overflow.layout_updated.connect(self.update_ribbon_height)
            self.tool_tabs_widgets[key] = scroll
            self._design_tab_titles[key] = title
            index = self.tool_tabs.addTab(scroll, title.upper())
            self.tool_tabs.tabBar().setTabData(index, key)
        self.tool_tabs.setTabVisible(self.tool_tabs.indexOf(self.tool_tabs_widgets['form']), False)
        self.tool_tabs.currentChanged.connect(self._design_tab_changed)
        self.leave_sketch_workspace()
        self.modeling_layout.addWidget(self.workspace_ribbon)
        self.application_menus.arrange()

        self.render_container = QtWidgets.QFrame()
        self.modeling_layout.addWidget(self.render_container, 1)
        self.add_timeline()
        self.printing_workspace = None
        self._printing_shortcuts = ()

    def design_ribbon_tabs(self):
        from UI.main.mesh_ribbon import create_mesh_tab
        from UI.main.surface_ribbon import create_surface_tab
        return (
            ('solid', 'Solid', self.create_solid_tab),
            ('surface', 'Surface', lambda: create_surface_tab(self)),
            ('mesh', 'Mesh', lambda: create_mesh_tab(self)),
            ('sheet_metal', 'Sheet Metal', self.create_sheet_metal_tab),
            ('plastic', 'Plastic', self.create_plastic_tab),
            ('manage', 'Manage', self.create_manage_tab),
            ('utilities', 'Utilities', self.create_utilities_tab),
        )

    def create_sheet_metal_tab(self):
        from UI.main.sheet_unfold_dialog import open_sheet_unfold_operation
        from UI.model.sheet_unfold import REFOLD_KIND, UNFOLD_HOLE_KIND, UNFOLD_KIND
        from UI.main.sheet_base_flange_dialog import open_sheet_base_flange
        from UI.main.sheet_edge_flange_dialog import open_sheet_edge_flange
        from UI.main.sheet_flat_pattern_dialog import open_flat_pattern, update_saved_flat_patterns
        from UI.main.sheet_line_bend_dialog import open_sheet_line_bend
        from UI.main.sheet_parallel_bend_dialog import open_parallel_bend
        from UI.main.sheet_opposite_returns_dialog import open_opposite_returns
        from UI.main.sheet_corner_relief_dialog import open_sheet_corner_relief
        from UI.main.sheet_perimeter_relief_dialog import open_sheet_perimeter_relief
        ribbon, layout = self.ribbon_layout()
        ribbon.setProperty('designRibbonKey', 'sheet_metal')
        self.ribbon_group(layout, 'create', 'Create', [
            ('sketch', 'Create sketch', self.open_sketch_command),
            ('sheet_base_flange', 'Base Flange', lambda: open_sheet_base_flange(self)),
            ('sheet_edge_flange', 'Edge Flange', lambda: open_sheet_edge_flange(self)),
            ('sheet_hem', 'Hem', lambda: open_sheet_edge_flange(self, start_hem=True)),
            ('sheet_line_bend', 'Bend from Sketch Line', lambda: open_sheet_line_bend(self)),
            ('sheet_parallel_bends', 'Parallel Bends…', lambda: open_parallel_bend(self)),
            ('sheet_position_bends', 'Parallel Bends by Distance…', lambda: open_parallel_bend(self, distance=True)),
            ('sheet_opposite_returns', 'Opposite Edge Returns…', lambda: open_opposite_returns(self)),
        ], {'sketch', 'sheet_base_flange', 'sheet_edge_flange', 'sheet_hem', 'sheet_line_bend'},
            wide=('sheet_parallel_bends', 'sheet_position_bends', 'sheet_opposite_returns'))
        self.ribbon_group(layout, 'modify', 'Modify', [
            ('sheet_corner_relief', 'Corner Relief', lambda: open_sheet_corner_relief(self)),
            ('sheet_perimeter_relief', 'Four-sided Perimeter Relief…', lambda: open_sheet_perimeter_relief(self)),
            ('sheet_unfold', 'Unfold', lambda: open_sheet_unfold_operation(self, UNFOLD_KIND)),
            ('sheet_unfold_hole', 'Cut Unfolded Sheet', lambda: open_sheet_unfold_operation(self, UNFOLD_HOLE_KIND)),
            ('sheet_refold', 'Refold', lambda: open_sheet_unfold_operation(self, REFOLD_KIND)),
        ], {'sheet_corner_relief', 'sheet_unfold', 'sheet_unfold_hole', 'sheet_refold'},
            wide=('sheet_perimeter_relief',))
        self.ribbon_group(layout, 'flat_pattern', 'Flat Pattern', [
            ('sheet_flat_pattern', 'Flat Pattern Preview', lambda: open_flat_pattern(self)),
            ('sheet_flat_pattern_update', 'Update Flat Pattern', lambda: update_saved_flat_patterns(self)),
        ], {'sheet_flat_pattern'}, wide=('sheet_flat_pattern_update',))
        layout.addStretch(1)
        return ribbon

    def create_plastic_tab(self):
        from UI.main.plastic_screw_boss_dialog import open_screw_boss
        ribbon, layout = self.ribbon_layout()
        ribbon.setProperty('designRibbonKey', 'plastic')
        create = ('extrude', 'hole', 'emboss', 'rectangular_pattern', 'circular_pattern', 'revolve', 'loft')
        modify = ('chamfer_selected', 'split_body', 'mirror', 'combine', 'thread', 'move', 'align', 'scale')
        operations = self._solid_ribbon_commands
        self.ribbon_group(layout, 'create', 'Create', [
            ('sketch', 'Create sketch', self.open_sketch_command),
            ('plastic_screw_boss', 'Screw Boss', lambda: open_screw_boss(self)),
            *(operations[key] for key in ('rib', 'web', *create)),
        ], {'sketch', 'plastic_screw_boss', 'rib', 'web'}, wide=create)
        self.ribbon_group(layout, 'modify', 'Modify', [
            operations[key] for key in ('fillet_selected', 'shell', 'draft', *modify)
        ], {'fillet_selected', 'shell', 'draft'}, wide=modify)
        layout.addStretch(1)
        return ribbon

    def create_manage_tab(self):
        from UI.main.named_project_versions_dialog import open_named_versions, promote_named_version, save_named_version
        from UI.main.parts_list import show_parts_list
        ribbon, layout = self.ribbon_layout()
        ribbon.setProperty('designRibbonKey', 'manage')
        self.ribbon_group(layout, 'parts', 'Parts List', [
            ('parts_list', 'Parts List…', lambda: show_parts_list(self)),
        ], {'parts_list'})
        self.ribbon_group(layout, 'versions', 'Local Versions', [
            ('named_version_open', 'Open Named Version…', lambda: open_named_versions(self)),
            ('named_version_save', 'Save Named Version…', lambda: save_named_version(self)),
            ('named_version_promote', 'Promote Local Version…', lambda: promote_named_version(self)),
        ], {'named_version_open', 'named_version_save'}, wide=('named_version_promote',))
        layout.addStretch(1)
        return ribbon

    def create_utilities_tab(self):
        from UI.main.utilities_ribbon import populate_utilities_ribbon
        ribbon, layout = self.ribbon_layout()
        ribbon.setProperty('designRibbonKey', 'utilities')
        populate_utilities_ribbon(self, layout)
        layout.addStretch(1)
        return ribbon

    def create_form_tab(self):
        ribbon, layout = self.ribbon_layout()
        ribbon.setProperty('designRibbonKey', 'form')
        self.ribbon_group(layout, 'create', 'Create', [
            ('form_plane', 'Form Plane…', self.open_form_plane),
            ('form_box', 'Form Box…', self.open_form_box),
            ('form_shared_box', 'Shared Cage Form Box…', self.open_shared_form_box),
        ], {'form_plane', 'form_box'}, wide=('form_shared_box',))
        self.ribbon_group(layout, 'modify', 'Modify', [
            ('form_edit', 'Edit Form Feature…', self.open_form_feature_picker),
            ('form_bridge', 'Bridge Form Planes…', self.open_form_bridge),
            ('form_cross_edges', 'Cross Local Form Edges…', self.choose_form_plane_cross),
            ('form_local_lattice', 'Local Form Lattice…', self.choose_form_plane_lattice),
            ('form_local_rows', 'Independent Local Form Rows…', self.choose_form_plane_row_mesh),
            ('form_local_tensor_basis', 'Independent Local Form Basis…', self.choose_form_plane_local_tensor_basis),
            ('form_t_mesh', 'Edit T-spline Mesh…', self.choose_form_plane_t_mesh),
            ('form_bridge_chain', 'Finish Form Bridge Chain…', self.open_form_bridge_chain),
            ('form_mosaic', 'Finish Form Mosaic…', self.open_form_mosaic),
            ('form_t_junction', 'Finish Form T Junction…', self.open_form_t_junction),
            ('form_t_junction_joint', 'Edit Form T Junction…', self.open_form_t_junction_joint),
            ('form_mosaic_joint', 'Edit Shared Form Joint…', self.open_form_mosaic_joint),
            ('form_box_solid_finish', 'Finish Form Box as Solid…', self.open_finish_form_box_solid),
            ('form_body_preflight', 'Repair Body…', self.open_form_body_preflight),
        ], {'form_edit', 'form_bridge'},
            wide=('form_t_mesh', 'form_body_preflight', 'form_cross_edges', 'form_local_lattice',
                  'form_local_rows', 'form_local_tensor_basis', 'form_t_junction_joint', 'form_mosaic_joint',
                  'form_bridge_chain', 'form_mosaic', 'form_t_junction', 'form_box_solid_finish'))
        self.ribbon_group(layout, 'workspace', 'Workspace', [
            ('form_return', 'Return to Design', self.leave_form_workspace),
        ], {'form_return'})
        layout.addStretch(1)
        return ribbon

    def sync_design_intent_tabs(self):
        from UI.model.design_intent import ASSEMBLY_DESIGN

        if not hasattr(self, 'tool_tabs') or not hasattr(self, 'tool_tabs_widgets'):
            return
        graph = getattr(self.action_manager, 'parametric_graph', None)
        assembly = getattr(graph, 'design_intent', None) == ASSEMBLY_DESIGN
        authoring = ('surface', 'mesh', 'sheet_metal', 'plastic')
        if assembly and self.tool_tabs.currentWidget() in {self.tool_tabs_widgets.get(key) for key in (*authoring, 'form')}:
            if (solid := self.tool_tabs_widgets.get('solid')) is not None:
                self.tool_tabs.setCurrentWidget(solid)
        for key in authoring:
            if (widget := self.tool_tabs_widgets.get(key)) is not None:
                index = self.tool_tabs.indexOf(widget)
                if index >= 0 and self.tool_tabs.isTabVisible(index) == assembly:
                    self.tool_tabs.setTabVisible(index, not assembly)

    def enter_form_workspace(self):
        from UI.model.design_intent import ASSEMBLY_DESIGN, ASSEMBLY_MODEL_NOTICE

        graph = getattr(self.action_manager, 'parametric_graph', None)
        if getattr(graph, 'design_intent', None) == ASSEMBLY_DESIGN:
            translate = getattr(getattr(self, 'shell_language', None), 'text', lambda text: text)
            self.report_status(translate(ASSEMBLY_MODEL_NOTICE))
            return False
        if not self._direct_model_allowed() or self.action_manager.active_component_occurrence is not None:
            return False
        form = self.tool_tabs_widgets['form']
        self.tool_tabs.setTabVisible(self.tool_tabs.indexOf(form), True)
        self.tool_tabs.setCurrentWidget(form)
        return True

    def leave_form_workspace(self):
        if not self._direct_model_allowed():
            return False
        form = self.tool_tabs_widgets['form']
        if self.tool_tabs.currentWidget() is form:
            self.tool_tabs.setCurrentWidget(self.tool_tabs_widgets.get(
                self._last_design_tab, self.tool_tabs_widgets['solid']))
        self.tool_tabs.setTabVisible(self.tool_tabs.indexOf(form), False)
        return True

    def open_finish_form_box_solid(self):
        from UI.main.form_box_finish_dialog import open_finish_form_box_solid

        return open_finish_form_box_solid(self)

    def open_finished_form_source(self, finish_id):
        from UI.model.form_box_solid_output import editable_source_of_finished_form

        manager = self.action_manager
        if not self._direct_model_allowed() or manager.active_component_occurrence is not None:
            return False
        tr = getattr(getattr(self, 'shell_language', None), 'text', str)
        try:
            source_id = editable_source_of_finished_form(manager.parametric_graph, finish_id, manager.current_part)
        except (ValueError, RuntimeError) as error:
            self.report_status(tr(str(error)))
            return False
        return self.open_form_box(edit_id=source_id)

    def open_form_feature_picker(self):
        if not self._direct_model_allowed():
            return False
        manager = self.action_manager
        graph = manager.parametric_graph
        if manager.active_component_occurrence is not None:
            return False
        tr = getattr(getattr(self, 'shell_language', None), 'text', lambda text: text)
        editors = {'form_plane': self.open_form_plane, 'form_box': self.open_form_box,
                   'form_bridge': self.open_form_bridge}
        choices = {f'{index}. {step.name}': step for index, step in enumerate(
            graph.features if graph is not None else (), 1)
            if step.kind in editors and step.id in graph.results and not step.suppressed}
        if not choices:
            self.report_status(tr('Create a Form feature before editing it.'))
            return False
        current = self._model_edit_baseline(manager, graph)
        picked, accepted = self.panel_inputs.getItem(self.window, 'Edit Form Feature…',
                                                      'Form feature', list(choices), 0, False)
        if not accepted or picked not in choices or not current() or not self._direct_model_allowed():
            return False
        step = choices[picked]
        return editors[step.kind](edit_id=step.id)

    def _design_tab_changed(self, index):
        key = self.tool_tabs.tabBar().tabData(index) if index >= 0 else None
        if key == 'mesh' and (mesh_commands := getattr(self, 'mesh_commands', None)) is not None:
            mesh_commands.refresh_availability()
        if key and key not in ('sketch', 'form') and not self.action_manager.sketch_editing:
            self._last_design_tab = key
        if key != 'form' and (form := self.tool_tabs_widgets.get('form')) is not None:
            form_index = self.tool_tabs.indexOf(form)
            if form_index >= 0 and self.tool_tabs.isTabVisible(form_index):
                self.tool_tabs.setTabVisible(form_index, False)
        self._label_design_workspace(key == 'form')
        self.refresh_ribbon_shortcuts()
        self.update_ribbon_height()

    def _label_design_workspace(self, in_form):
        printing = getattr(self, 'printing_workspace', None)
        if printing is not None and not printing.isHidden():
            return
        switcher = self.workspace_switcher
        language = getattr(self, 'shell_language', None)
        name = 'Form workspace' if in_form else 'Design workspace'
        switcher.setText('FORM' if in_form else 'DESIGN')
        switcher.setAccessibleName(language.text(name) if language is not None else name)
        if language is not None:
            language.translate(switcher)

    def refresh_workspace_menu(self):
        menu = self.workspace_switcher.menu()
        menu.clear()
        translate = getattr(getattr(self, 'shell_language', None), 'text', str)
        printing = self.printing_workspace is not None and not self.printing_workspace.isHidden()
        menu.setMinimumWidth(max(198, menu.fontMetrics().horizontalAdvance(translate('3D Printing')) + 100))
        solid = self.tool_tabs_widgets['solid']

        def show_solid():
            if printing:
                self.leave_printing_workspace()
            self.tool_tabs.setCurrentWidget(solid)

        action = menu.addAction(tool_icon('box'), translate('Solid'), show_solid)
        action.setCheckable(True)
        action.setChecked(not printing and self.tool_tabs.currentWidget() is solid)
        action = menu.addAction(tool_icon('utilities_printing'), translate('3D Printing'),
                                lambda: None if printing else self.enter_printing_workspace())
        action.setCheckable(True)
        action.setChecked(printing)
        manager = self.action_manager
        action.setEnabled(not (manager.sketch_editing or manager.selecting_sketch_plane
                               or manager.interaction_locked or getattr(self, 'timeline_preview', None) is not None))

    def enter_printing_workspace(self):
        manager = self.action_manager
        if (manager.sketch_editing or manager.selecting_sketch_plane or manager.interaction_locked
                or getattr(self, 'timeline_preview', None) is not None):
            self.report_status('Finish the open command and return to the end of the Timeline first.')
            return False
        if self.printing_workspace is None:
            from UI.main.printing_workspace import PrintingWorkspace
            self.printing_workspace = PrintingWorkspace(self)
            self.printing_workspace.hide()
            self.modeling_layout.addWidget(self.printing_workspace, 1)
            self.workspace_ribbon_row.addWidget(self.printing_workspace.toolbar, 1)
        if self.printing_workspace.isHidden():
            # Window-scoped CAD commands must not edit a hidden model.
            available = {'Cancel', 'Open Project', 'Save Project', 'Save Project As',
                         'Save Recovery Snapshot', 'New Project',
                         'Close document tab', 'Previous document', 'Next document', 'Toggle Data Panel', 'Full Screen'}
            self._printing_shortcuts = tuple((shortcut, shortcut.isEnabled()) for name, (shortcut, _) in
                                             getattr(self, 'shortcut_registry', {}).items() if name not in available)
            for shortcut, _ in self._printing_shortcuts:
                shortcut.setEnabled(False)
        self.render_container.hide()
        self.timeline_strip.hide()
        self.tool_tabs.hide()
        if menus := getattr(self, 'application_menus', None):
            menus.tools_button.setEnabled(False)
        self.workspace_switcher.setText('3D PRINTING')
        self.workspace_switcher.setAccessibleName('3D Printing workspace')
        if language := getattr(self, 'shell_language', None):
            language.translate(self.workspace_switcher)
        self.workspace_ribbon_row.setContentsMargins(10, 4, 8, 4)
        self.printing_workspace.toolbar.show()
        self.printing_workspace.show()
        self.printing_workspace.activate()
        return True

    def leave_printing_workspace(self):
        if self.printing_workspace is not None:
            self.printing_workspace.hide()
            self.printing_workspace.toolbar.hide()
            self.workspace_ribbon_row.setContentsMargins(6, 0, 0, 0)
        for shortcut, enabled in self._printing_shortcuts:
            shortcut.setEnabled(enabled)
        self._printing_shortcuts = ()
        self.refresh_ribbon_shortcuts(force=True)
        if menus := getattr(self, 'application_menus', None):
            menus.tools_button.setEnabled(True)
        self.workspace_switcher.setText('DESIGN')
        self.workspace_switcher.setAccessibleName('Design workspace')
        if language := getattr(self, 'shell_language', None):
            language.translate(self.workspace_switcher)
        self.tool_tabs.show()
        self.sync_document_modeling_mode()
        self.render_container.show()

    def send_project_to_printing_workspace(self, path):
        from UI.main.project_access_mode import project_access

        if project_access(self).offline is not None:
            tr = getattr(getattr(self, 'shell_language', None), 'text', str)
            self.report_status(tr('Sending a saved project to 3D Printing is unavailable in Project Offline Mode.'))
            return False
        if self.enter_printing_workspace():
            self.printing_workspace.send_paths((path,))

    def set_data_panel_visible(self, visible):
        if visible:
            self.data_panel.refresh()
        self.data_panel.setVisible(visible)

    def update_ribbon_height(self, *args):
        ribbon = self.tool_tabs.currentWidget()
        if ribbon is not None:
            preferences = getattr(self, 'preferences', {})
            compact = preferences.get('compact')
            target = (84 if compact else 94) if preferences.get('ribbon_labels') else (76 if compact else 82)
            scale = preferences.get('text_scale', 100)
            header_height = self.tool_tabs.tabBar().sizeHint().height()
            finish = self.tool_tabs.cornerWidget(QtCore.Qt.TopRightCorner)
            if finish is not None and not finish.isHidden():
                header_height = max(header_height, finish.sizeHint().height())
            # Once laid out, use the actual tab chrome, including native
            # pane insets. The tab bar's hint alone can leave the bottom of
            # the ribbon outside its viewport on some platforms and fonts.
            if ribbon.viewport().isVisible() and ribbon.viewport().height() > 0:
                header_height = self.tool_tabs.height() - ribbon.viewport().height()
            minimum = header_height + ribbon.widget().minimumSizeHint().height()
            height = max(target, round(target * scale / 100.), minimum)
            if self.tool_tabs.minimumHeight() != height or self.tool_tabs.maximumHeight() != height:
                self.tool_tabs.setFixedHeight(height)

    def leave_sketch_workspace(self):
        self.tool_tabs.setCurrentWidget(self.tool_tabs_widgets.get(
            getattr(self, '_last_design_tab', 'solid'), self.tool_tabs_widgets['solid']))
        self.tool_tabs.setTabVisible(self.tool_tabs.indexOf(self.tool_tabs_widgets['sketch']), False)
        self.update_tool_state()
        if (insertion := getattr(self, '_insert_sketch_return', None)) is not None:
            self._insert_sketch_return = None
            graph, step, _ = insertion
            if self.action_manager.parametric_graph is graph:
                self.move_history_marker(step)

    def add_application_bar(self):
        bar_button = partial(chrome_button, neutral=True)
        bar = QtWidgets.QFrame()
        bar.setObjectName('applicationBar')
        layout = QtWidgets.QHBoxLayout(bar)
        self.application_bar = bar
        layout.setContentsMargins(6, 1, 6, 1)
        layout.setSpacing(3)
        self.home_button = bar_button('app_home', 'Home: New Design and Recent Projects', lambda: self.documents.toggle_home())
        self.home_button.setObjectName('appHome')
        self.home_button.setCheckable(True)
        layout.addWidget(self.home_button)
        self.data_panel_toggle = bar_button('data_panel', 'Show or hide Data Panel (Ctrl+Alt+P)')
        self.data_panel_toggle.setObjectName('dataPanelToggle')
        self.data_panel_toggle.setCheckable(True)
        layout.addWidget(self.data_panel_toggle)
        self.browser_toggle = bar_button('browser', 'Show or hide model browser (Ctrl+Alt+B)')
        self.browser_toggle.setCheckable(True)
        self.browser_toggle.setChecked(True)

        self.model_commands = QtWidgets.QWidget(bar)
        actions = QtWidgets.QHBoxLayout(self.model_commands)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(2)
        from UI.main.application_menus import ApplicationMenus
        self.application_menus = ApplicationMenus(self, bar)
        self.file_menu = self.application_menus.file
        self.tools_menu = self.application_menus.tools
        actions.addWidget(self.application_menus.file_button)
        actions.addWidget(self.application_menus.tools_button)
        actions.addWidget(bar_button('save', 'Save model (Ctrl+S)', lambda: self.command_actions['save'].trigger()))
        for key, title, callback in (
                ('undo', 'Undo solid operation (Ctrl+Z)', lambda: self.apply_model_history()),
                ('redo', 'Redo solid operation (Ctrl+Y)', lambda: self.apply_model_history(redo=True))):
            action = QtGui.QAction(tool_icon(key), title, bar)
            action.triggered.connect(callback)
            self.global_actions.append(action)
            actions.addWidget(bar_button(key, title, action.trigger))
        layout.addWidget(self.model_commands)
        self.document_label = QtWidgets.QLabel()
        self.document_label.setObjectName('documentLabel')
        self.document_label.setProperty('shellLiteralText', True)
        self.document_label.setTextFormat(QtCore.Qt.PlainText)
        self.document_label.setMaximumWidth(360)
        self.set_document_path(None)
        layout.addWidget(self.document_label)
        self.document_label.hide()
        self.document_tabs = DocumentTabBar()
        self.document_tabs.setObjectName('documentTabs')
        self.document_tabs.setDrawBase(False)
        self.document_tabs.setAccessibleName('Open projects')
        self.document_tabs.setTabsClosable(True)
        self.document_tabs.setMovable(True)
        self.document_tabs.setUsesScrollButtons(True)
        self.document_tabs.setElideMode(QtCore.Qt.ElideMiddle)
        self.document_tabs.setExpanding(True)
        layout.addWidget(self.document_tabs, 1)
        self.new_document_button = bar_button('app_new_tab', 'New Design (Ctrl+N)', lambda: self.documents.new())
        self.new_document_button.setObjectName('newDocumentButton')
        layout.addWidget(self.new_document_button)
        layout.addWidget(self.browser_toggle)
        layout.addWidget(bar_button('inspect', 'Find a command (S)', self.show_command_search))
        layout.addWidget(bar_button('view_options', 'Preferences', self.open_preferences))
        self.main_layout.addWidget(bar)

    def set_document_path(self, path):
        self.document_path = path
        self.refresh_document_caption()
        if hasattr(self, 'model_browser'):
            cloud = getattr(getattr(getattr(self, 'documents', None), 'current', None), 'fusion', None)
            display = path or (cloud.name if cloud else None)
            name = Path(display).stem if display else 'Untitled model'
            self.model_browser.set_document_name(name, str(display) if display else name, unnamed=display is None)

    def refresh_document_caption(self):
        if (label := getattr(self, 'document_label', None)) is None:
            return
        cloud = getattr(getattr(getattr(self, 'documents', None), 'current', None), 'fusion', None)
        path = self.document_path or (cloud.name if cloud else None)
        translate = getattr(getattr(self, 'shell_language', None), 'text', str)
        name = Path(path).stem if path else translate('Untitled model')
        width = max(1, label.maximumWidth() - 26)
        text = QtGui.QFontMetrics(label.font()).elidedText(name, QtCore.Qt.ElideMiddle, width)
        label.setText(text)
        label.setToolTip(str(path) if path else name)

    def _active_command_catalog(self):
        tab = self.tool_tabs_widgets['sketch'] if self.action_manager.sketch_editing else self.tool_tabs.currentWidget()
        index = self.tool_tabs.indexOf(tab)
        workspace = self.tool_tabs.tabBar().tabData(index) if index >= 0 else None
        workspace = workspace or 'solid'
        entries = {}
        # The menu tree also contains panel captions and pin controls. Only
        # actual registered ribbon commands belong in search.
        for group in tab.findChildren(RibbonGroup) if tab is not None else ():
            for key, action in group.commands.items():
                entries.setdefault(key, action)
        from UI.main.sketch_to_model import include_model_catalog
        include_model_catalog(self,entries)
        for action in self.global_actions:
            if not action.isSeparator() and action.text() and action.menu() is None:
                entries.setdefault(action.property('commandId') or action.text(), action)
        return workspace, entries

    def palette_shortcut_catalog(self):
        if not all(hasattr(self, field) for field in ('tool_tabs', 'tool_tabs_widgets', 'action_manager', 'global_actions')):
            return None, {}
        workspace, actions = self._active_command_catalog()
        by_binding, ambiguous = {}, set()
        for key, action in actions.items():
            binding = self.ribbon_shortcut_binding(action)
            if binding is None:
                continue
            if binding in by_binding:
                ambiguous.add(binding)
            by_binding[binding] = key
        for binding in ambiguous:
            by_binding.pop(binding)
        return workspace, by_binding

    def show_command_search(self):
        if self.action_manager.interaction_locked:
            return
        workspace, entries = self._active_command_catalog()
        if workspace == 'mesh' and (mesh_commands := getattr(self, 'mesh_commands', None)) is not None:
            mesh_commands.refresh_availability()
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        palette = CommandPalette(self.window, entries, self.settings, workspace, self.command_unavailable,
                                 translate=translate)
        cursor = QtGui.QCursor.pos()
        anchor = (cursor if self.plotter.rect().contains(self.plotter.mapFromGlobal(cursor))
                  else self.plotter.mapToGlobal(self.plotter.rect().center()))
        palette.open_at(anchor + QtCore.QPoint(8, 8))
        if palette.exec() == QtWidgets.QDialog.Accepted and palette.action is not None:
            palette.action.trigger()
        palette.deleteLater()

    def command_unavailable(self, key, action):
        if notice := self.design_command_notice(action):
            return notice
        manager = self.action_manager
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        if getattr(manager, 'active_component_occurrence', None) is not None and action.property('requiresRootContext'):
            return self._component_context_notice()
        if (mesh_commands := getattr(self, 'mesh_commands', None)) is not None:
            if reason := mesh_commands.reason(key):
                return reason
        if manager.sketch_editing:
            from UI.main.sketch_to_model import can_finish_sketch_for,unfinished_sketch_reason
            if can_finish_sketch_for(action) and (reason:=unfinished_sketch_reason(manager)):
                return translate(reason)
        if not action.isEnabled():
            return translate('Finish the active command first.')
        needs_body = {'appearance', 'physical_material', 'inspect_model', 'inspect_body', 'inspect_edges',
                      'section_analysis', 'interference', 'center_of_mass', 'draft_analysis', 'zebra_analysis',
                      'environment_analysis', 'curvature_analysis', 'comb_analysis', 'isocurve_analysis', 'shell', 'hole', 'fillet_all',
                      'fillet_selected', 'chamfer_selected', 'chamfer_all', 'thread', 'draft', 'split_face', 'split_body', 'combine'}
        if key in needs_body and manager.current_part is None:
            return translate('Create or open a solid body first.')
        if key == 'inspect' and manager.current_part is None and not visible_profile_actors(manager):
            return translate('Show a solid or a sketch profile.')
        if key == 'inspect_edges' and not manager.selected_edge_indices:
            return translate('Select one or more edges.')
        if key == 'inspect_face' and (getattr(manager, 'selected_face_id', -1) < 0
                                      and getattr(manager, 'selected_profile_index', None) is None):
            return translate('Select a face or a sketch profile.')
        if key == 'inspect_body' and len(self.selected_body_targets()) != 1:
            return translate('Select exactly one body.')
        return ''

    def add_timeline(self):
        strip = QtWidgets.QFrame()
        strip.setObjectName('timelineBar')
        strip.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        layout = QtWidgets.QHBoxLayout(strip)
        layout.setContentsMargins(4, 1, 5, 1)
        layout.setSpacing(1)
        strip.setAccessibleName('Timeline')
        self.timeline_controls = []
        for title, step in (('First timeline entry', 'first'), ('Previous timeline entry', -1),
                            ('Next timeline entry', 1), ('Last timeline entry', 'last')):
            button = chrome_button('timeline_first', title, lambda _checked=False, step=step: self.step_timeline(step))
            button.setIconSize(QtCore.QSize(16, 16))
            button.setFixedWidth(20)
            self.timeline_controls.append(button)
            layout.addWidget(button)
        self.timeline_widget = TimelineList()
        self.timeline_widget.can_reorder = lambda: (self.action_manager.parametric_graph is not None
                                                    and not self.action_manager.interaction_locked
                                                    and not self.action_manager.sketch_editing and self.timeline_preview is None
                                                    and not self.timeline_component_filter_active())
        self.timeline_widget.move_requested.connect(self.reorder_timeline)
        self.timeline_widget.range_move_requested.connect(self.reorder_timeline_range)
        self.timeline_widget.can_move_marker = self.can_move_history_marker
        self.timeline_widget.marker_requested.connect(self.move_history_marker)
        self.timeline_widget.group_toggle_requested.connect(self.toggle_timeline_group_at)
        self.timeline_widget.setObjectName("solidTimeline")
        self.timeline_widget.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.timeline_widget.setAccessibleName('Model timeline')
        self.timeline_widget.setIconSize(QtCore.QSize(17, 17))
        self.timeline_widget.setFlow(QtWidgets.QListView.LeftToRight)
        self.timeline_widget.setWrapping(False)
        self.timeline_widget.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.timeline_widget.setFixedHeight(30)
        self.timeline_widget.setHorizontalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.timeline_widget.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.timeline_widget.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.timeline_widget.currentRowChanged.connect(self.navigate_timeline)
        self.timeline_widget.itemSelectionChanged.connect(self.refresh_timeline_geometry)
        self.timeline_widget.itemClicked.connect(self.pick_extrusion_timeline_sketch)
        self.timeline_widget.itemDoubleClicked.connect(self.inspect_timeline_entry)
        self.timeline_widget.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.timeline_widget.customContextMenuRequested.connect(self.timeline_context_menu)
        layout.addWidget(self.timeline_widget, 1)
        self.history_play_button = chrome_button('history_play', 'Play or pause history preview',
                                                 self.toggle_history_playback)
        self.history_play_button.setIconSize(QtCore.QSize(16, 16))
        self.history_play_button.setFixedWidth(20)
        self.history_play_button.setToolButtonStyle(QtCore.Qt.ToolButtonIconOnly)
        layout.insertWidget(2, self.history_play_button)

        self.history_options = chrome_button('view_options', 'Timeline settings')
        self.history_options.setObjectName('timelineOptions')
        self.history_options.setIconSize(QtCore.QSize(16, 16))
        self.history_options.setFixedWidth(22)
        self.refresh_history_icons()
        self.history_options.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        menu = QtWidgets.QMenu(self.history_options)
        self.history_options.setMenu(menu)
        layout.addWidget(self.history_options)
        self.history_preview_action = menu.addAction('Preview history')
        self.history_preview_action.setCheckable(True)
        self.history_preview_action.setToolTip('Show the selected timeline step. Esc returns to the current model.')
        self.history_preview_action.toggled.connect(self.toggle_history_preview)
        self.history_edit_action = menu.addAction('Edit at history marker', lambda: self.edit_at_history_marker())
        self.history_marker_action = menu.addAction('Scroll to history marker', self.scroll_to_history_marker)
        language = getattr(getattr(self, 'shell_language', None), 'text', lambda text: text)
        self.timeline_filter_action = menu.addAction(language('Hide all inactive features'))
        self.timeline_filter_action.setObjectName('timelineHideInactiveComponents')
        self.timeline_filter_action.setToolTip(language('Keep the active component, shared steps and unresolved history visible.'))
        self.timeline_swatches_action = menu.addAction(language('Component Color Swatch'))
        self.timeline_swatches_action.setObjectName('timelineComponentSwatches')
        self.timeline_swatches_action.setToolTip(language('Show the same component colors in the Browser and Timeline.'))
        settings = getattr(self, 'settings', None)
        for action, key in ((self.timeline_filter_action, 'timeline/hide_inactive_components'),
                            (self.timeline_swatches_action, 'timeline/component_swatches')):
            action.setCheckable(True)
            action.setEnabled(False)
            if settings is not None:
                action.setChecked(settings.value(key, False, type=bool) is True)
            action.toggled.connect(self.change_timeline_component_display)
        self.history_insert_sketch_menu = self.add_insert_sketch_menu(menu)
        self.history_insert_move_action = self.add_insert_move_action(menu)
        self.history_insert_fillet_action = self.add_insert_fillet_action(menu)
        self.history_insert_chamfer_action = self.add_insert_chamfer_action(menu)
        menu.addSeparator()

        self.history_popup_controls = QtWidgets.QWidgetAction(menu)
        controls = QtWidgets.QWidget(menu)
        controls_layout = QtWidgets.QFormLayout(controls)
        controls_layout.setContentsMargins(10, 4, 10, 8)
        controls_layout.setSpacing(5)
        self.history_speed = QtWidgets.QComboBox()
        self.history_speed.setAccessibleName('History playback speed')
        self.history_speed.setToolTip('History playback speed')
        for label, interval in (('0.5×', 2000), ('1×', 1000), ('2×', 500), ('4×', 250)):
            self.history_speed.addItem(label, interval)
        self.history_speed.setCurrentIndex(1)
        controls_layout.addRow('Playback speed', self.history_speed)

        self.history_scrub_row = QtWidgets.QWidget(controls)
        scrub_layout = QtWidgets.QHBoxLayout(self.history_scrub_row)
        scrub_layout.setContentsMargins(0, 0, 0, 0)
        scrub_layout.setSpacing(8)
        self.history_slider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.history_slider.setAccessibleName('Timeline position')
        self.history_slider.setToolTip('Drag to preview a timeline step.')
        self.history_slider.setPageStep(1)
        self.history_slider.setTracking(True)
        self.history_slider.valueChanged.connect(self.seek_history)
        self.history_slider.sliderPressed.connect(self.begin_history_scrub)
        self.history_slider.sliderReleased.connect(self.end_history_scrub)
        scrub_layout.addWidget(self.history_slider, 1)
        self.history_position = QtWidgets.QLabel()
        scrub_layout.addWidget(self.history_position)
        controls_layout.addRow('Timeline position', self.history_scrub_row)
        self.history_popup_controls.setDefaultWidget(controls)
        menu.addAction(self.history_popup_controls)
        self.history_resume_after_scrub = False

        self.history_playback_timer = QtCore.QTimer(strip)
        self.history_playback_timer.setInterval(self.history_speed.currentData())
        self.history_speed.currentIndexChanged.connect(
            lambda _index: self.history_playback_timer.setInterval(self.history_speed.currentData()))
        self.history_playback_timer.timeout.connect(self.advance_history_playback)
        self.timeline_scroll_rail = TimelineScrollRail(self.timeline_widget, strip)
        self.timeline_strip = strip
        getattr(self, 'modeling_layout', self.main_layout).addWidget(strip)

    def update_timeline_controls(self):
        if not hasattr(self, 'timeline_controls'):
            return
        self.refresh_timeline_geometry()
        row, last = self.timeline_widget.currentRow(), self.timeline_widget.count() - 1
        parametric = self.action_manager.parametric_graph is not None and last > 0
        can_preview = parametric and self.can_move_history_marker()
        self.history_preview_action.setEnabled(can_preview)
        previewing = self.timeline_preview is not None
        marker = getattr(self.action_manager, 'marker_edit', None)
        self.history_edit_action.setEnabled(previewing and can_preview and row < last)
        self.history_edit_action.setVisible(previewing)
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda text: text)
        self.history_preview_action.setText(translate('Return to model' if previewing or marker else 'Preview history'))
        if previewing:
            position = row
        elif marker:
            position = marker.step
        else:
            position = last if parametric else self.action_manager.timeline.cursor
        self.timeline_widget.set_marker_row(position)
        self.history_play_button.setEnabled(can_preview)
        self.history_popup_controls.setVisible(parametric)
        self.history_popup_controls.setEnabled(can_preview)
        position = self.timeline_widget.marker_row
        self.history_marker_action.setEnabled(self.timeline_widget.marker_item(position) is not None)
        if (menu := getattr(self, 'history_insert_sketch_menu', None)) is not None:
            menu.setEnabled((previewing or marker is not None) and can_preview)
            face = next(action for action in menu.actions() if action.objectName() == 'timelineInsertSketchFace')
            face.setEnabled(self.can_pick_sketch_face())
        if (action := getattr(self, 'history_insert_move_action', None)) is not None:
            action.setEnabled(self.can_insert_timeline_move())
        if (action := getattr(self, 'history_insert_fillet_action', None)) is not None:
            action.setEnabled(self.can_insert_timeline_fillet())
        if (action := getattr(self, 'history_insert_chamfer_action', None)) is not None:
            action.setEnabled(self.can_insert_timeline_chamfer())
        with QtCore.QSignalBlocker(self.history_slider):
            self.history_slider.setRange(0, max(0, last))
            self.history_slider.setValue(max(0, position))
        self.history_position.setText(f'{max(0, position)} / {max(0, last)}')
        can_step = can_preview if parametric else not self.action_manager.interaction_locked
        for index, button in enumerate(self.timeline_controls):
            button.setEnabled(can_step and (position > 0 if index < 2
                                           else position < last or index == 3 and previewing))

    def scroll_to_history_marker(self):
        item = self.timeline_widget.marker_item(self.timeline_widget.marker_row)
        if item is not None:
            self.timeline_widget.scrollToItem(item, QtWidgets.QAbstractItemView.PositionAtCenter)

    def step_timeline(self, step):
        if self.action_manager.interaction_locked and getattr(self, 'timeline_preview', None) is None:
            return
        last = self.timeline_widget.count() - 1
        position = self.timeline_widget.marker_row
        row = (0 if step == 'first' else last if step == 'last'
               else self.timeline_widget.next_filtered_position(position, step)
               if self.timeline_component_filter_active() else position + step)
        row = min(last, max(0, row))
        if self.action_manager.parametric_graph is not None and (self.timeline_preview is None or step == 'last'):
            self.move_history_marker(row)
        else:
            self.timeline_widget.setCurrentRow(row)

    def toggle_history_playback(self):
        if self.history_slider.isSliderDown() or not self.can_move_history_marker():
            return
        if self.timeline_preview is None:
            self.move_history_marker(0)
        if self.history_playback_timer.isActive():
            self.pause_history_playback()
            return
        if self.timeline_widget.currentRow() == self.timeline_widget.count() - 1:
            self.step_timeline('first')
        if self.timeline_preview is not None:
            self.start_history_playback()

    def set_history_play_icon(self, playing):
        button = self.history_play_button
        label = 'Pause' if playing else 'Play'
        button.setText(label)
        button.setAccessibleName(label)
        button.setToolTip(label + ' history preview')
        color = QtWidgets.QApplication.palette().color(QtGui.QPalette.ButtonText).name()
        button.setIcon(timeline_control_icon('pause' if playing else 'play', color))

    def refresh_history_icons(self):
        color = QtWidgets.QApplication.palette().color(QtGui.QPalette.ButtonText).name()
        for button, key in zip(self.timeline_controls, ('first', 'previous', 'next', 'last')):
            button.setIcon(timeline_control_icon(key, color))
        timer = getattr(self, 'history_playback_timer', None)
        self.set_history_play_icon(timer is not None and timer.isActive())
        self.history_options.setIcon(timeline_control_icon('options', color))

    def start_history_playback(self):
        self.history_playback_timer.start()
        self.set_history_play_icon(True)

    def pause_history_playback(self):
        self.history_playback_timer.stop()
        self.set_history_play_icon(False)

    def advance_history_playback(self):
        if self.timeline_preview is not None and self.history_playback_timer.isActive():
            self.step_timeline(1)

    def seek_history(self, row):
        last = self.timeline_widget.count() - 1
        if row == last and not self.history_slider.isSliderDown():
            self.move_history_marker(row)
        elif self.timeline_preview is not None:
            self.timeline_widget.setCurrentRow(row)
            if self.history_playback_timer.isActive():
                self.history_playback_timer.start()
        elif row < last:
            self.move_history_marker(row)

    def begin_history_scrub(self):
        self.history_resume_after_scrub = self.history_playback_timer.isActive()
        self.pause_history_playback()

    def end_history_scrub(self):
        resume = self.history_resume_after_scrub
        self.history_resume_after_scrub = False
        if self.history_slider.value() == self.timeline_widget.count() - 1:
            self.move_history_marker(self.history_slider.value())
        elif (resume and self.timeline_preview is not None
                and self.timeline_widget.currentRow() < self.timeline_widget.count() - 1):
            self.start_history_playback()
        
    def add_3d_viewport(self):
        render_layout = QtWidgets.QHBoxLayout(self.render_container)
        render_layout.setContentsMargins(0,0,0,0)
        render_layout.setSpacing(0)

        self.viewport = QtWidgets.QFrame(self.render_container)
        render_layout.addWidget(self.viewport)
        viewport_layout = QtWidgets.QVBoxLayout(self.viewport)
        viewport_layout.setContentsMargins(0, 0, 0, 0)
        # Request the framebuffer format before QtInteractor initializes OpenGL.
        render_window = vtk.vtkRenderWindow()
        render_window.SetAlphaBitPlanes(1)
        self.plotter = QtInteractor(self.viewport, rw=render_window, multi_samples=0)
        viewport_layout.addWidget(self.plotter)
        from UI.main.model_browser import ModelBrowserPanel
        self.browser_panel = ModelBrowserPanel(self.viewport)
        if hasattr(self, 'settings'):
            self.browser_panel.user_width = self.settings.value('layout/browser_width', 272, type=int)
            self.browser_panel.width_changed.connect(lambda width: self.settings.setValue('layout/browser_width', width))
        self.model_browser = self.browser_panel.tree
        if (mesh_commands := getattr(self, 'mesh_commands', None)) is not None:
            self.model_browser.itemSelectionChanged.connect(mesh_commands.refresh_availability)
        if hasattr(self, 'action_manager'):
            self.selection_summary = SelectionSummary(self.viewport, self.action_manager, self.edit_selection_filters)
            self.model_browser.scene_selection_changed.connect(self.selection_summary.refresh)
        self.model_browser.command_requested.connect(self.run_browser_command)
        self.model_browser.object_command_requested.connect(self.run_browser_object_command)
        self.model_browser.appearance_removal_review = self.review_appearance_removal
        self.model_browser.itemClicked.connect(self.pick_extrusion_browser_sketch)
        self.browser_toggle.toggled.connect(self.browser_panel.setVisible)
        self.plotter.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.plotter.customContextMenuRequested.connect(self.show_scene_context_menu)
        self.add_viewport_navigation()
        self.sketch_precision = SketchPrecisionEditor(
            self.plotter, self.finish_sketch_interaction, self.cancel_selection,
            translate=lambda phrase: self.shell_language.text(phrase),
        )
        from UI.main.sketch_polygon_sides import SketchPolygonSides
        self.sketch_polygon_sides = SketchPolygonSides(self.plotter)
        self.sketch_dimension_editor = SketchDimensionEditor(
            self.plotter, translate=lambda phrase: self.shell_language.text(phrase)
            if getattr(self, "shell_language", None) is not None else phrase)
        self.sketch_snap_hint = SketchSnapHint(
            self.plotter, translate=lambda phrase: self.shell_language.text(phrase)
            if getattr(self, "shell_language", None) is not None else phrase)
        self.operation_panel = OperationPanel(self.viewport)
        panel_layout = QtWidgets.QVBoxLayout(self.operation_panel)
        panel_layout.setContentsMargins(1, 1, 1, 1)
        panel_layout.setSpacing(0)
        self.operation_title = QtWidgets.QToolButton()
        self.operation_title.setCheckable(True)
        self.operation_title.setChecked(True)
        self.operation_title.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.operation_title.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.operation_title.setObjectName('operationTitle')
        panel_layout.addWidget(self.operation_title)
        self.operation_content = QtWidgets.QWidget()
        self.operation_content.setObjectName('operationContent')
        content_layout = QtWidgets.QVBoxLayout(self.operation_content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        self.operation_scroll = QtWidgets.QScrollArea()
        self.operation_scroll.setWidgetResizable(True)
        self.operation_scroll.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Ignored)
        self.operation_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.operation_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.operation_scroll.setWidget(self.operation_content)
        panel_layout.addWidget(self.operation_scroll, 1)
        footer = QtWidgets.QFrame()
        footer.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        footer.setObjectName('operationFooter')
        footer_layout = QtWidgets.QVBoxLayout(footer)
        footer_layout.setContentsMargins(8, 4, 8, 5)
        panel_layout.addWidget(footer)
        footer.hide()
        self.operation_panel.footer = footer
        self.operation_panel.title = self.operation_title
        self.operation_panel.content = self.operation_content
        self.operation_content.installEventFilter(self.operation_panel)
        self.operation_panel.scroll = self.operation_scroll
        self.operation_title.toggled.connect(self.operation_scroll.setVisible)
        self.operation_title.toggled.connect(lambda expanded: self.operation_title.setArrowType(
            QtCore.Qt.DownArrow if expanded else QtCore.Qt.RightArrow))
        self.operation_title.toggled.connect(self.operation_panel.queue_reposition)
        self.operation_panel.hide()
        if hasattr(self, 'action_manager'):
            self.sketch_palette = SketchPalette(self)
            self.finish_sketch_button = self.sketch_palette.finish
            self.operation_panel.visibility_changed.connect(self.sketch_palette.reposition)

    def run_browser_command(self, command):
        form_route = {'surface_body_edit_form_plane': self.open_form_plane,
                      'surface_body_edit_form_bridge': self.open_form_bridge,
                      'surface_body_edit_bezier': self.open_bezier_surface,
                      'surface_body_edit_rail_patch': self.open_rail_patch}
        verb, separator, identity = command.partition(':')
        if separator and verb in ('project_component_origin', 'project_independent_component_origin'):
            return self.project_sketch_component_origin(keep_link=verb == 'project_component_origin', occurrence=identity)
        if separator and verb in form_route:
            return form_route[verb](edit_id=identity)
        if separator and verb == 'surface_body_rail_patch':
            return self.open_rail_patch(surface_id=identity)

        if verb == 'new_child_component' and separator:
            from UI.main.component_commands import open_new_component
            return open_new_component(self, parent=identity)
        if verb in ('ground_child', 'unground_child', 'pin_component', 'unpin_component') and separator:
            from UI.main.component_commands import ground_child_command, pin_component_command

            if verb in ('ground_child', 'unground_child'):
                return ground_child_command(self, identity, verb == 'ground_child')
            return pin_component_command(self, identity, verb == 'pin_component')
        if verb=='new_component_datum' and separator:
            return self.open_component_datum(identity)
        if command == 'change_document_modeling_mode':
            return self.change_document_modeling_mode()
        if command == 'activate_root':
            return self.activate_component_context(None)
        if command.startswith('activate_component:'):
            return self.activate_component_context(command.removeprefix('activate_component:'))
        if command == 'insert_derived_parameters':
            from UI.main.derive_parameter_pin_commands import insert_parameter_pin
            return insert_parameter_pin(self)
        if command.startswith('derive_parameters:'):
            from UI.main.derive_parameter_pin_commands import parameter_pin_command
            _, operation, identity = command.split(':', 2)
            return parameter_pin_command(self, identity, operation)
        if command == 'insert_derived_sketch':
            from UI.main.derive_sketch_commands import insert_derived_sketch
            return insert_derived_sketch(self)
        if command.startswith('derive_sketch:'):
            from UI.main.derive_sketch_commands import derived_sketch_command
            _, operation, identity = command.split(':', 2)
            return derived_sketch_command(self, identity, operation)
        if verb == 'save_component_project_copy' and separator:
            from UI.main.component_project_copy_dialog import save_component_copy_as
            return save_component_copy_as(self, identity)
        if command == 'derive_to_new':
            from UI.main.derive_commands import derive_to_new_design
            return derive_to_new_design(self)
        if command == 'insert_derive':
            from UI.main.derive_commands import insert_derive
            return insert_derive(self)
        if command.startswith('derive:'):
            from UI.main.derive_commands import derive_command
            _, operation, key = command.split(':', 2)
            return derive_command(self, key, operation)
        if command == 'insert_external_component':
            from UI.main.external_component_commands import insert_external_component
            return insert_external_component(self)
        if command.startswith('external_component:'):
            from UI.main.external_component_commands import external_command
            _, operation, occurrence = command.split(':', 2)
            return external_command(self, occurrence, operation)
        if command.startswith('copy_component:'):
            from UI.main.linked_component_commands import copy_component
            return copy_component(self, command.removeprefix('copy_component:'))
        if command.startswith('edit_component_mirror:'):
            return self.open_mirror_component(edit_id=command.removeprefix('edit_component_mirror:'))
        if command.startswith('mirror_component:'):
            return self.open_mirror_component(command.removeprefix('mirror_component:'))
        if command in ('paste_linked_component', 'paste_new_component'):
            from UI.main.linked_component_commands import paste_component, paste_new_component
            return (paste_component if command == 'paste_linked_component' else paste_new_component)(self)
        if verb == 'spatial_component_pattern' and separator:
            return self.open_spatial_component_pattern(occurrence=identity)
        if command.startswith('edit_linked_position:'):
            occurrence = command.removeprefix('edit_linked_position:')
            graph = self.action_manager.parametric_graph
            step = next((step for step in graph.features
                         if step.kind == 'local_component_instance' and step.parameters.get('occurrence') == occurrence),
                        None) if graph is not None else None
            return step is not None and self.edit_component_pattern_or_position(step)
        if command.startswith('component_appearance:'):
            return self.open_appearance({('component', command.removeprefix('component_appearance:'))})
        if command.startswith('component_material:'):
            return self.open_physical_material(occurrence=command.removeprefix('component_material:'))
        if command.startswith('component_properties:'):
            return self.show_component_properties(command.removeprefix('component_properties:'))
        if command.startswith('duplicate_component:'):
            from UI.main.component_commands import duplicate_component
            return duplicate_component(self, command.removeprefix('duplicate_component:'))
        if command.startswith('delete_component_history:'):
            from UI.main.delete_objects import delete_object
            return delete_object(self, occurrence=command.removeprefix('delete_component_history:'))
        if command.startswith('remove_component:'):
            from UI.main.remove_objects import remove_from_model
            return remove_from_model(self, occurrence=command.removeprefix('remove_component:'))
        if verb == 'position_mesh_component' and separator:
            from UI.main.mesh_component_motion_dialog import position_mesh_component
            return position_mesh_component(self, identity)
        if command.startswith('orient_components:'):
            from UI.main.component_position_set import position_components
            return position_components(self, tuple(command.split(':')[1:]), rigid=True)
        if command.startswith('position_components:'):
            from UI.main.component_position_set import position_components
            return position_components(self, tuple(command.split(':')[1:]))
        if command.startswith('translate_component:'):
            from UI.main.component_commands import translate_component
            return translate_component(self, command.removeprefix('translate_component:'))
        if command.startswith('surface_body_thicken:'):
            return self.open_thicken_surface(surface_id=command.split(':', 1)[1])
        if command.startswith('surface_body_untrim_circular:'):
            return self.open_selective_untrim(command.split(':', 1)[1])
        if command.startswith('surface_body_untrim_internal_loops:'):
            return self.open_selective_untrim(command.split(':',1)[1],multi=True)
        if command.startswith('surface_body_untrim_internal_loop:'):
            return self.open_selective_untrim(command.split(':', 1)[1], native=True)
        if command.startswith('surface_body_untrim:'):
            return self.untrim_surface_body(command.split(':', 1)[1])
        if command.startswith('surface_body_offset_torus:'):
            return self.open_toroidal_offset(surface_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit_torus_offset:'):
            return self.open_toroidal_offset(edit_id=command.split(':', 1)[1])
        if command.startswith('surface_body_torus_sector:'):
            return self.open_toroidal_sector(surface_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit_torus_sector:'):
            return self.open_toroidal_sector(edit_id=command.split(':', 1)[1])
        if command.startswith('surface_body_divide_torus:'):
            return self.open_toroidal_subdivision(surface_id=command.split(':', 1)[1])
        if command.startswith('surface_body_extend_torus:'):
            return self.open_toroidal_extension(surface_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit_extend_torus:'):
            return self.open_toroidal_extension(edit_id=command.split(':', 1)[1])
        if command.startswith('surface_body_offset_sphere:'):
            return self.open_spherical_offset(surface_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit_sphere_offset:'):
            return self.open_spherical_offset(edit_id=command.split(':', 1)[1])
        if command.startswith('surface_body_offset_cone:'):
            return self.open_conical_offset(surface_id=command.split(':', 1)[1])
        if command.startswith('surface_body_offset_cylinder:'):
            return self.open_cylindrical_offset(surface_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit_cone_offset:'):
            return self.open_conical_offset(edit_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit_cylinder_offset:'):
            return self.open_cylindrical_offset(edit_id=command.split(':', 1)[1])
        if command.startswith('surface_body_offset:'):
            return self.open_offset_surface(surface_id=command.split(':', 1)[1])
        if command.startswith('surface_body_two_point_patch:'):
            return self.open_two_point_patch(surface_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit_two_point_patch:'):
            return self.open_two_point_patch(edit_id=command.split(':', 1)[1])
        if command.startswith('surface_body_point_patch:'):
            return self.open_point_patch(surface_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit_point_patch:'):
            return self.open_point_patch(edit_id=command.split(':', 1)[1])
        if command.startswith('surface_body_sew_tolerant:'):
            return self.open_tolerant_stitch(surface_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit_sew_tolerant:'):
            return self.open_tolerant_stitch(edit_id=command.split(':', 1)[1])
        if command.startswith('surface_body_convex_stitch:'):
            return self.open_convex_stitch(surface_id=command.split(':', 1)[1])
        if command.startswith('surface_body_capped_stitch:'):
            return self.open_capped_stitch(surface_id=command.split(':', 1)[1])
        if command.startswith('surface_body_closed_stitch:'):
            return self.open_closed_stitch(surface_id=command.split(':', 1)[1])
        if command.startswith('surface_body_sew:'):
            return self.open_shell_stitch(surface_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit_sew:'):
            return self.open_shell_stitch(edit_id=command.split(':', 1)[1])
        if command.startswith('surface_body_select_region:'):
            from UI.main.shell_face_region import select_shell_region
            return select_shell_region(self, command.removeprefix('surface_body_select_region:'))
        if command.startswith('surface_body_axial_offset:'):
            from UI.main.axial_surface_range import open_axial_surface_offset

            return open_axial_surface_offset(self, source_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit_axial_offset:'):
            from UI.main.axial_surface_range import open_axial_surface_offset

            return open_axial_surface_offset(self, edit_id=command.split(':', 1)[1])
        if command.startswith('surface_body_axial_range:'):
            from UI.main.axial_surface_range import open_axial_surface_range

            return open_axial_surface_range(self, source_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit_axial_range:'):
            from UI.main.axial_surface_range import open_axial_surface_range

            return open_axial_surface_range(self, edit_id=command.split(':', 1)[1])
        if command.startswith('surface_body_axial_wall:'):
            from UI.main.axial_surface_wall import open_axial_surface_wall

            return open_axial_surface_wall(self, shell_id=command.split(':', 1)[1])
        if command.startswith('surface_body_extract_spans:'):
            from UI.main.extract_generated_span import open_extract_generated_span

            return open_extract_generated_span(self, command.split(':', 1)[1])
        if command.startswith('surface_body_copy_form_shell:'):
            return self.open_copy_form_chain_shell(command.split(':', 1)[1])
        if command.startswith('surface_body_copy_form_charts:'):
            return self.open_copy_form_chain_charts(command.split(':', 1)[1])
        if command.startswith('surface_body_unstitch:'):
            return self.open_unstitch_surface(command.split(':', 1)[1])
        if separator and verb == 'surface_body_bezier_continuation':
            return self.open_polygonal_spline_range(source_id=identity,continuation=True)
        if separator and verb == 'surface_body_polygonal_spline_range':
            return self.open_polygonal_spline_range(source_id=identity)
        if separator and verb == 'surface_body_edit_polygonal_spline_range':
            return self.open_polygonal_spline_range(edit_id=identity)
        if separator and verb == 'surface_body_trim_extrusion_round_slot':
            return self.open_extrusion_round_slot(surface_id=identity)
        if separator and verb == 'surface_body_edit_extrusion_round_slot':
            return self.open_extrusion_round_slot(edit_id=identity)
        if verb in ('surface_body_trim_parametric_range','surface_body_extend_parametric_range') and separator:
            return self.open_parametric_surface_range(surface_id=identity,trim=verb=='surface_body_trim_parametric_range')
        if command.startswith('surface_body_isocurve:'):
            return self.open_isocurve_analysis(surface_id=command.split(':', 1)[1])
        if command.startswith('surface_body_inspect_shell:'):
            return self.inspect_open_shell(command.split(':', 1)[1])
        if command.startswith('surface_body_stitch:'):
            return self.open_planar_stitch(surface_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit_stitch:'):
            return self.open_planar_stitch(edit_id=command.split(':', 1)[1])
        if command.startswith('surface_body_extend_cylinder:'):
            return self.open_extend_cylinder(surface_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit_extend_cylinder:'):
            return self.open_extend_cylinder(edit_id=command.split(':', 1)[1])
        if command.startswith('surface_body_extend_opposite:'):
            return self.open_extend_opposite(surface_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit_extend_opposite:'):
            return self.open_extend_opposite(edit_id=command.split(':', 1)[1])
        if command.startswith('surface_body_extend:'):
            return self.open_extend_surface(surface_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit_extend:'):
            return self.open_extend_surface(edit_id=command.split(':', 1)[1])
        if command.startswith(('surface_body_mirror_surface:', 'surface_body_edit_mirror_surface:')):
            from UI.main.surface_body_mirror_dialog import open_surface_body_mirror
            verb, identity = command.split(':', 1)
            return open_surface_body_mirror(
                self, **({'edit_id': identity} if verb == 'surface_body_edit_mirror_surface' else {'surface_id': identity}))
        if command.startswith('surface_body_rect_pattern:'):
            from UI.main.surface_body_pattern_dialog import open_surface_body_pattern
            return open_surface_body_pattern(self, command.split(':', 1)[1])
        if command.startswith('surface_body_restore_outer_trim:'):
            return self.open_restore_outer_trim(command.split(':', 1)[1])
        if command.startswith('surface_body_projected_split:'):
            return self.open_projected_spline_split(surface_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit_projected_split:'):
            return self.open_projected_spline_split(edit_id=command.split(':', 1)[1])
        if command.startswith('surface_body_split_trim:'):
            return self.open_split_trim_surface(command.split(':', 1)[1])
        if command.startswith('surface_body_trim_by_solid:'):
            return self.open_solid_surface_trim(surface_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit_trim_by_solid:'):
            return self.open_solid_surface_trim(edit_id=command.split(':', 1)[1])
        if command.startswith('surface_body_trim:'):
            return self.open_trim_surface(surface_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit_trim:'):
            return self.open_trim_surface(edit_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit_boundary:'):
            return self.open_boundary_patch(edit_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit_ruled_loft:'):
            return self.open_ruled_surface_loft(edit_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit_loft:'):
            return self.open_loft_surface(edit_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit_arc_sweep:'):
            return self.open_arc_sweep_surface(edit_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit_sweep:'):
            return self.open_sweep_surface(edit_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit_revolve:'):
            return self.open_revolve_surface(edit_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit_extrude:'):
            return self.open_extrude_surface(edit_id=command.split(':', 1)[1])
        if command.startswith('surface_body_edit:'):
            return self.open_offset_surface(edit_id=command.split(':', 1)[1])
        if command == 'new_component':
            return self.new_component()
        if command == 'components_from_root_bodies':
            return self.create_components_from_bodies(all_root=True)
        if command.startswith('mesh_properties:'):
            return self.show_mesh_properties(command.split(':', 1)[1])
        if command.startswith('mesh_move_owner:'):
            from UI.main.mesh_owner_dialog import move_meshes_to_component
            return move_meshes_to_component(self, (command.removeprefix('mesh_move_owner:'),))
        if command.startswith('mesh_collection:'):
            from UI.main.mesh_collection_commands import edit_mesh_collection
            _, action, identity = command.split(':', 2)
            return edit_mesh_collection(self, (identity,), action)
        if command.startswith('mesh_repair_copy:'):
            return self.repair_mesh_as_copy(command.split(':', 1)[1])
        if command in ('new_draft', 'new_zebra', 'new_curvature', 'new_comb', 'new_environment'):
            return self.surface_analysis.open(command.removeprefix('new_'))
        if command.startswith('surface_') and ':' in command:
            verb, identity = command.split(':', 1)
            methods = {'surface_edit': self.surface_analysis.edit, 'surface_toggle': self.surface_analysis.toggle,
                       'surface_show': lambda key: self.surface_analysis.toggle(key, True),
                       'surface_hide': lambda key: self.surface_analysis.toggle(key, False),
                       'surface_rename': self.surface_analysis.rename, 'surface_remove': self.surface_analysis.remove}
            if verb in methods:
                return methods[verb](identity)
        if command == 'new_mass':
            return self.mass_analysis.open()
        if command.startswith('mass_') and ':' in command:
            verb, identity = command.split(':', 1)
            methods = {'mass_edit': self.mass_analysis.open, 'mass_toggle': self.mass_analysis.toggle,
                       'mass_show': lambda key: self.mass_analysis.toggle(key, True),
                       'mass_hide': lambda key: self.mass_analysis.toggle(key, False),
                       'mass_rename': self.mass_analysis.rename, 'mass_remove': self.mass_analysis.remove}
            if verb in methods:
                return methods[verb](identity)
        if command == 'new_section':
            return self.section_analysis.open()
        if command.startswith('section_') and ':' in command:
            action, identity = command.split(':', 1)
            methods = {'section_edit': self.section_analysis.open, 'section_toggle': self.section_analysis.toggle,
                       'section_show': lambda key: self.section_analysis.toggle(key, True),
                       'section_hide': lambda key: self.section_analysis.toggle(key, False),
                       'section_rename': self.section_analysis.rename, 'section_remove': self.section_analysis.remove}
            if action in methods:
                return methods[action](identity)
        if command == 'projection':
            self.command_actions['projection'].trigger()
        elif command == 'new_named_view':
            self.view_controls.save_view()
        elif command == 'named_view_with_display':
            self.view_controls.save_view(with_display=True)
        elif command == 'manage_named_views':
            self.view_controls.manage_views()
        elif command.startswith('rename_view:'):
            self.view_controls.rename_view(command.removeprefix('rename_view:'))
        elif command.startswith('update_view:'):
            self.view_controls.update_view(command.removeprefix('update_view:'))
        elif command.startswith('remove_view:'):
            self.view_controls.remove_view(command.removeprefix('remove_view:'))
        elif command == 'parameters':
            if not self.action_manager.interaction_locked:
                self.edit_graph_parameters()
        elif command.startswith('view:'):
            self.view_controls.apply_view(command[5:])
        elif command.startswith('selection_set:'):
            self.selection_sets.select(command.removeprefix('selection_set:'))
        elif command.startswith('update_selection_set:'):
            self.selection_sets.update(command.removeprefix('update_selection_set:'))
        else:
            self.set_standard_view(command)

    def open_sketch_command(self):
        manager = self.action_manager
        if manager.interaction_locked:
            return
        if manager.sketch_editing:
            self.action_manager_ui.activate_scetch_mode(self.tool_tabs, 'sketch')
        elif not manager.selecting_sketch_plane:
            if manager.active_component_occurrence is None:
                manager.activate_sketch_mode(use_preselection=True)
            else:
                manager.activate_sketch_mode(use_preselection=True, for_component=True)

    def select_project_objects(self, keys):
        if self.action_manager.project_selection.select(keys):
            self.model_browser.sync_scene_selection()

    def zoom_to_project_body(self, index):
        manager = self.action_manager
        bodies = manager.current_part.solids() if manager.current_part is not None else ()
        if 0 <= index < len(bodies):
            bounds = bodies[index].bounding_box()
            self.plotter.reset_camera(bounds=(bounds.min.X, bounds.max.X, bounds.min.Y, bounds.max.Y,
                                              bounds.min.Z, bounds.max.Z))
            self.plotter.render()

    def find_body_feature(self, index):
        graph = self.action_manager.parametric_graph
        if graph is not None:
            names = graph.body_names.get(graph.latest_solid_id, ())
            name = names[index] if 0 <= index < len(names) else None
            if name and name.startswith('body:'):
                self.focus_timeline_feature(name.split(':', 2)[1])

    def focus_timeline_feature(self, feature_id):
        return self.reveal_timeline_feature(feature_id)

    def explode_selected_sketch_text(self, index):
        from UI.model.sketch_explode_text import explode_sketch_text

        manager = self.action_manager
        graph, sketch_id = manager.history_edit_graph, manager.history_edit_id
        if (graph is None or sketch_id is None or not manager.sketch_editing or manager.interaction_locked
                or manager.active_tool is not None or manager.sketch_modifier is not None):
            return False
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda text: text)
        try:
            candidate, outlines = explode_sketch_text(graph, sketch_id, index)
            return self.preview_sketch_spline_refit(
                graph, sketch_id, candidate, ('entity', outlines[0]), 'Explode Text',
                'Convert this text to exact editable outline curves? The text and font settings will no longer be editable.',
                'Text converted to editable outline curves.')
        except (ValueError, RuntimeError) as exc:
            self.report_status(translate(str(exc)))
            return False

    def edit_dimension_at(self, position):
        manager = self.action_manager
        if (not manager.sketch_editing or manager.history_edit_id is None or manager.sketch_modifier is not None
                or manager.active_tool is not None or not (manager.history_dimension_labels
                    or manager.history_constraint_labels or manager.history_offset_badges.labels
                    or manager.history_pattern_badges.labels)):
            return False
        x, y = self.scene_selection._display_point(position)
        cursor = round(x), round(y)
        # A visible value at this exact pixel is the explicit edit target.
        # Only the generous nearby hit box yields to other annotation badges.
        if (dimension := manager._history_dimension_at(cursor, exact=True)) is not None:
            return self.edit_scene_dimension(index=dimension)
        constraint = manager.history_constraint_at(cursor, include_dimensions=False)
        if constraint is not None:
            return self.inspect_sketch_constraint(constraint)
        offset = manager.history_offset_at(cursor)
        if offset is not None:
            return self.edit_sketch_offset_distance(offset)
        pattern = manager.history_pattern_at(cursor)
        if pattern is not None:
            return self.edit_sketch_pattern_at(pattern)
        dimension = manager.history_constraint_at(cursor)
        return self.edit_scene_dimension(index=dimension) if dimension is not None else False

    def edit_sketch_pattern_at(self, identifier):
        from UI.model.sketch_pattern import sketch_pattern_entry

        manager = self.action_manager
        if (manager.history_edit_graph is None or manager.history_edit_id is None or manager.interaction_locked
                or manager.active_tool is not None or manager.sketch_modifier is not None):
            return False
        try:
            entry = sketch_pattern_entry(manager.history_edit_graph, manager.history_edit_id, identifier)
        except ValueError as exc:
            self.report_status(str(exc))
            return False
        edit = self.sketch_tools.edit_circular if entry['kind'] == 'circular' else self.sketch_tools.edit_rectangular
        return edit(identifier)

    def start_inline_dimension_input(self, dimension, preview, finish, anchor, *, name=False):
        return self.sketch_dimension_editor.begin(
            dimension, preview, finish, anchor, unit=self.action_manager.document_units,
            name=name, restore_focus=True)

    def edit_scene_dimension(self, *, index=None, dimension=None, name=False):
        from UI.model.sketch_dimension_session import SketchDimensionSession
        manager = self.action_manager
        if manager.history_edit_id is None or manager.sketch_modifier is not None or manager.active_tool is not None:
            return False
        session = SketchDimensionSession(manager, 'auto', inline=self.start_inline_dimension_input, standalone=True)
        manager.sketch_modifier = session
        try:
            if index is not None:
                return session.edit_existing(index, name=name)
            return session._edit(dimension)
        except (ValueError, RuntimeError) as exc:
            manager.sketch_modifier = None
            manager.status_callback(str(exc))
            return False

    def dimension_selected_sketch_entity(self, mode, entity_index):
        from UI.model.sketch_constraints import segment_reference
        from UI.model.sketch_dimensions import dimension_from_selection
        manager = self.action_manager
        graph, feature_id = manager.history_edit_graph, manager.history_edit_id
        parameters = next(feature.parameters for feature in graph.features if feature.id == feature_id)
        state = graph.results[feature_id].constraint_status
        offset = next((segment for index, segment in manager.history_selected_segments if index == entity_index), 0)
        ref = segment_reference(parameters['entities'], entity_index, offset)
        dimension = dimension_from_selection(mode, [ref], state) if ref is not None else None
        if dimension is None:
            raise ValueError('Select geometry supported by this dimension.')
        for index, entry in enumerate(parameters.get('constraints', [])):
            if entry['kind'] == dimension['kind'] and (entry['entities'] == dimension['entities']
                    or mode == 'distance' and entry['entities'] == dimension['entities'][::-1]):
                return self.edit_scene_dimension(index=index)
        return self.edit_scene_dimension(dimension=dimension)

    def inspect_sketch_constraint(self, index):
        return self.action_manager.select_history_constraint(index)

    def set_objects_visible(self, keys, visible):
        self.model_browser.set_object_visibility({key: visible for key in keys})

    def toggle_selected_visibility(self, *, from_browser=False):
        manager = self.action_manager
        if (manager.sketch_editing or manager.pending_sketch or not manager.scene_selection_enabled()
                or self.panel_inputs.active_dialog is not None):
            return
        browser = self.model_browser
        keys = browser.selected_object_keys() if from_browser else manager.project_selection.keys()
        values = {key: item.checkState(0) != QtCore.Qt.Checked for key in keys
                  if (item := browser.object_rows.get(key)) is not None
                  and item.data(0, QtCore.Qt.CheckStateRole) is not None}
        if not values:
            return

        # Do not leave a highlight over newly hidden geometry. The Browser can
        # keep its own selected rows so one more V can show those objects.
        manager.clear_scene_selection(render=False)
        # Keep occurrence selection even when hidden, so a second V can show it.
        manager.project_selection.components.update(key[1] for key in values if key[0] == 'component')
        browser.set_object_visibility(values)
        if from_browser:
            with QtCore.QSignalBlocker(browser):
                for key in keys:
                    if (item := browser.object_rows.get(key)) is not None:
                        item.setSelected(True)
        if (documents := getattr(self, 'documents', None)) is not None:
            documents.refresh()

    def show_all_geometry(self):
        self.end_isolation()
        self.set_objects_visible([key for key in self.model_browser.object_rows
                                  if key[0] in ('body', 'component', 'sketch', 'legacy_sketch')], True)

    def isolate_objects(self, keys):
        self.end_isolation()
        browser = self.model_browser
        current = {key: item.checkState(0) == QtCore.Qt.Checked for key, item in browser.object_rows.items()
                   if key[0] in ('body', 'sketch', 'legacy_sketch') and item.data(0, QtCore.Qt.CheckStateRole) is not None}
        self.isolated_visibility = self.action_manager.current_part, current
        browser.set_object_visibility({key: key in keys for key in current})

    def end_isolation(self):
        original = getattr(self, 'isolated_visibility', None)
        self.isolated_visibility = None
        if original is not None and original[0] is self.action_manager.current_part:
            self.model_browser.set_object_visibility(original[1])

    def new_component(self):
        from UI.main.component_commands import open_new_component
        return open_new_component(self)

    def commit_body_ownership_drag(self, plan, destination):
        from UI.main.component_commands import commit_body_ownership_transfer
        return commit_body_ownership_transfer(self, plan, destination)

    def transfer_component_bodies(self, key=None):
        from UI.main.component_commands import move_bodies_to_component
        return move_bodies_to_component(self, key)

    def create_components_from_bodies(self, key=None, *, all_root=False):
        from UI.main.components_from_bodies import open_components_from_bodies
        return open_components_from_bodies(self, key, all_root=all_root)

    def run_browser_object_command(self, command, key):
        manager = self.action_manager
        browser = self.model_browser
        opacity = None
        if command == 'opacity':
            key, opacity = key
        item = browser.object_rows.get(key)
        if (item is None or manager.interaction_locked or manager.sketch_editing or manager.pending_sketch
                or manager.selecting_sketch_plane or manager.profile_selection_callback is not None):
            return
        if key[0] == 'tangent_relationship':
            graph = manager.parametric_graph
            if graph is None or not self._direct_model_allowed():
                return False
            feature = graph.feature_step(key[1])
            if feature is None or feature.kind != 'tangent_slider_relationship':
                return False
            if command == 'tangent_timeline':
                return self.reveal_timeline_feature(feature.id)
            if manager.active_component_occurrence is not None:
                return False
            if command == 'tangent_edit':
                return self.open_tangent_relationship(edit_id=feature.id)
            if command == 'tangent_drive':
                return self.open_tangent_drive(feature.id)
            if command == 'tangent_suppress':
                try:
                    return self.apply_timeline_suppression(graph, {feature.id}, not feature.suppressed)
                except (ValueError, RuntimeError) as error:
                    self.report_status(str(error))
                    return False
            return False
        if key[0] == 'motion_link':
            if not self._direct_model_allowed() or (graph := manager.parametric_graph) is None:
                return False
            feature = graph.feature_step(key[1])
            if feature is None or feature.kind != 'motion_link_scalar_pair':
                return False
            if command == 'motion_link_timeline':
                return self.reveal_timeline_feature(feature.id)
            if manager.active_component_occurrence is not None:
                return False
            if command == 'motion_link_edit':
                return self.open_motion_link(feature.id)
            if command == 'motion_link_animate':
                return self.animate_linked_joint(feature.id)
            if command == 'motion_link_suppress':
                try:
                    return self.apply_timeline_suppression(graph, {feature.id}, not feature.suppressed)
                except (ValueError, RuntimeError) as exc:
                    self.report_status(str(exc))
                    return False
            return False
        if key[0] == 'joint':
            from UI.main.joint_relationship_commands import run_joint_relationship_command
            return run_joint_relationship_command(self, command, key[1])
        if command == 'create_components_from_bodies' and key[0] == 'body':
            return self.create_components_from_bodies(key)
        if command == 'remove_from_model' and key[0] == 'body':
            from UI.main.remove_objects import remove_from_model
            return remove_from_model(self, key=key)
        if command == 'move_to_component' and key[0] == 'body':
            self.transfer_component_bodies(key)
            return
        if command == 'edit_construction_feature' and key[0] == 'datum':
            graph = manager.parametric_graph
            feature = graph.feature_step(key[1]) if graph is not None else None
            if feature is not None and feature.id in graph.results:
                return self.edit_feature_settings(feature)
        if command == 'edit_user_frame' and key[0] == 'datum':
            graph = manager.parametric_graph
            feature = next((item for item in graph.features if item.id == key[1]), None) if graph else None
            if feature is not None:
                return self.open_user_coordinate_system(editing=feature)
        if command == 'axes_from_user_frame' and key[0] == 'datum':
            return self.add_axes_from_user_frame(key[1])
        if command in ('datum_resize_default', 'datum_resize_extended') and key[0] == 'datum':
            return self.change_datum_display(key[1], command.rsplit('_', 1)[-1])
        if command == 'joint_origin_direction' and key[0] == 'datum':
            from UI.main.joint_origin_commands import reorient_joint_origin
            reorient_joint_origin(self, key[1])
            return
        if command == 'joint_origin_offsets' and key[0] == 'datum':
            from UI.main.joint_origin_commands import edit_joint_origin_offsets
            edit_joint_origin_offsets(self, key[1])
            return
        if command == 'joint_origin_plane' and key[0] == 'datum':
            from UI.main.joint_origin_commands import joint_origin_plane
            joint_origin_plane(self, key[1])
            return
        if command == 'redefine_sketch_plane' and key[0] == 'sketch':
            self.redefine_project_sketch_plane(key[1])
            return
        if command == 'save_sketch_dxf' and key[0] == 'sketch':
            self.save_sketch_dxf(key[1])
            return
        if command == 'appearance' and key[0] == 'body':
            selection = set(browser.selected_object_keys())
            self.open_appearance(selection if key in selection else {key})
            return
        if command == 'physical_material' and key[0] == 'body':
            selection = set(browser.selected_object_keys())
            self.open_physical_material(selection if key in selection else {key})
            return
        if command == 'body_properties' and key[0] == 'body':
            self.show_body_properties(key[1])
            return
        browser.setEnabled(False)
        try:
            if command == 'rename':
                self.rename_browser_object(key, item.text(0))
            elif command == 'opacity' and key[0] == 'body':
                self.change_body_opacity(key, opacity)
            elif command == 'opacity' and key[0] == 'component':
                self.change_component_opacity(key, opacity)
            elif command == 'delete':
                self.delete_browser_object(key, item.text(0), item.checkState(0) == QtCore.Qt.Checked)
            elif command == 'edit_sketch':
                graph = manager.parametric_graph
                feature = next((item for item in graph.features if item.id == key[1]), None) if graph else None
                if feature is not None and feature.id in graph.results:
                    self.edit_project_sketch(feature)
            elif command == 'isolate':
                self.isolate_objects({key})
            elif command == 'focus':
                self.zoom_to_project_body(key[1])
            elif command == 'timeline':
                if key[0] == 'body':
                    self.find_body_feature(key[1])
                else:
                    self.focus_timeline_feature(key[1])
        except (ValueError, RuntimeError) as exc:
            QtWidgets.QMessageBox.warning(self.window, 'Project browser', str(exc))
        finally:
            browser.setEnabled(True)

    def change_component_opacity(self, key, opacity=None):
        manager = self.action_manager
        graph = manager.parametric_graph
        if graph is None or not self._direct_model_allowed():
            return False
        browser = self.model_browser
        baseline, part = browser.component_opacity_snapshot(), manager.current_part
        selected = set(browser.selected_object_keys()) | manager.project_selection.keys()
        targets = {identity for kind, identity in selected if kind == 'component'} if key in selected else {key[1]}
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda text: text)
        if opacity is None:
            current = {browser.component_opacity(occurrence) for occurrence in targets}
            value = next(iter(current)) if len(current) == 1 else DEFAULT_BODY_OPACITY
            opacity, accepted = self.panel_inputs.getInt(
                self.window, translate('Custom Opacity…'), translate('Opacity (%)'), value,
                MIN_BODY_OPACITY, DEFAULT_BODY_OPACITY, 1)
            if not accepted:
                return False
        if (manager.parametric_graph is not graph or manager.current_part is not part
                or browser.component_opacity_snapshot() != baseline or not self._direct_model_allowed()):
            return False
        if browser.apply_component_opacity(targets, opacity):
            self.report_status(translate('Component opacity set to {opacity}%.').format(opacity=opacity))
            return True
        return False

    def change_body_opacity(self, key, opacity=None):
        manager = self.action_manager
        if (manager.current_part is None or manager.interaction_locked or manager.sketch_editing
                or manager.pending_sketch or manager.selecting_sketch_plane
                or manager.profile_selection_callback is not None):
            return False
        browser = self.model_browser
        selected = set(browser.selected_object_keys()) | manager.project_selection.keys()
        targets = {index for kind, index in selected if kind == 'body'} if key in selected else {key[1]}
        graph, part = manager.parametric_graph, manager.current_part
        if opacity is None:
            current = {browser.body_opacity(index) for index in targets}
            value = next(iter(current)) if len(current) == 1 else DEFAULT_BODY_OPACITY
            opacity, accepted = self.panel_inputs.getInt(
                self.window, 'Custom Opacity', 'Opacity (%)', value,
                MIN_BODY_OPACITY, DEFAULT_BODY_OPACITY, 1)
            if not accepted:
                return False
        if manager.current_part is not part or manager.parametric_graph is not graph:
            raise ValueError('The model changed while setting opacity.')
        if browser.apply_body_opacity(targets, opacity):
            self.report_status(f'Body opacity set to {opacity}%.')
            return True
        return False

    def delete_browser_object(self, key, name, visible):
        manager = self.action_manager
        graph = manager.parametric_graph
        kind, identity = key
        if kind == 'body' and graph is not None:
            from UI.main.delete_objects import delete_object
            return delete_object(self, key=key)
        dependents = []
        if kind in ('sketch', 'datum'):
            removed = graph.deletion_order(identity)
            dependents = [feature.name for feature in removed if feature.id != identity]
            explanation = 'These dependent steps will also be deleted.'
        else:
            explanation = ''
        if not self.confirm_browser_deletion(name, dependents, explanation):
            return
        if kind in ('sketch', 'datum'):
            manager.install_parametric_graph(graph.without_features(removed), allow_empty=True)
        elif kind == 'body':
            manager.delete_snapshot_body(identity)
        elif kind in ('construction', 'legacy_sketch'):
            manager.delete_auxiliary_project_object(key, visible)

    def confirm_browser_deletion(self, name, dependents, explanation):
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        dialog = QtWidgets.QDialog(self.window)
        dialog.setWindowTitle(translate('Delete from project'))
        layout = QtWidgets.QVBoxLayout(dialog)
        prompt = QtWidgets.QLabel(translate('Delete “{name}”?').format(name=name))
        prompt.setTextFormat(QtCore.Qt.PlainText)
        prompt.setWordWrap(True)
        layout.addWidget(prompt)
        if dependents:
            instruction = QtWidgets.QLabel(explanation)
            instruction.setTextFormat(QtCore.Qt.PlainText)
            instruction.setWordWrap(True)
            layout.addWidget(instruction)
            steps = QtWidgets.QListWidget()
            steps.setAccessibleName(translate('Affected timeline steps'))
            steps.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
            steps.addItems(dependents)
            steps.setFixedHeight(min(190, 10 + 23 * len(dependents)))
            layout.addWidget(steps)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        delete = buttons.addButton(translate('Delete'), QtWidgets.QDialogButtonBox.DestructiveRole)
        delete.clicked.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        layout.addWidget(buttons)
        dialog.resize(390, dialog.sizeHint().height())
        return dialog.exec() == QtWidgets.QDialog.Accepted

    def rename_browser_object(self, key, current_name):
        manager = self.action_manager
        graph, part = manager.parametric_graph, manager.current_part
        value, accepted = self.panel_inputs.getText(self.window, 'Rename object', 'Name', text=current_name)
        if not accepted or value == current_name:
            return
        name = validate_display_name(value)
        if manager.parametric_graph is not graph or manager.current_part is not part:
            raise ValueError('The model changed while entering the name.')
        if key[0] in ('feature', 'sketch', 'datum'):
            manager.rename_parametric_feature(key[1], name)
        else:
            self.model_browser.rename_display_object(key, name)

    def redefine_project_sketch_plane(self, sketch_id):
        from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
        from UI.model.sketch_plane_preview import SketchPlanePreview

        manager = self.action_manager
        graph = manager.parametric_graph
        document = getattr(getattr(self, 'documents', None), 'current', None)
        occurrence = manager.active_component_occurrence
        if graph is None or not self._direct_model_allowed():
            self.report_status('Finish the active tool before redefining a sketch plane.')
            return False
        def grouped_ids():
            return {key for group in getattr(self, 'timeline_groups', ()) for key in group['features']}

        baseline = graph.to_data()
        visible_surfaces = {item.identity: item for item in manager.visible_independent_surface_sources()}
        preview = SketchPlanePreview(manager.plotter, graph, sketch_id)
        try:
            translate = getattr(getattr(self, 'shell_language', None), 'text', str)
            dialog = SketchRedefinePlaneDialog(graph, sketch_id, self.window, units=manager.document_units,
                                               preview=preview.show, translate=translate, protected_ids=grouped_ids(),
                                               visible_surface_ids=visible_surfaces, component_occurrence=occurrence)
            try:
                accepted = self.panel_inputs.exec_dialog(dialog) == QtWidgets.QDialog.Accepted
                plan = dialog.plan
            finally:
                preview.close()
                dialog.deleteLater()
            if not accepted or plan is None:
                return False
            if (self.action_manager is not manager or manager.parametric_graph is not graph
                    or getattr(getattr(self, 'documents', None), 'current', None) is not document
                    or graph.to_data() != baseline or not self._direct_model_allowed()
                    or manager.active_component_occurrence != occurrence):
                raise ValueError('The model changed while choosing the new sketch plane.')
            if (surface := plan.support_surface) is not None:
                witness = visible_surfaces.get(surface.source_id)
                if witness is None or not any(witness.corresponds(item)
                                              for item in manager.visible_independent_surface_sources()):
                    raise ValueError('The selected support surface changed or is hidden. Select it again.')
            if plan.advanced_datum is not None and set(plan.advanced_datum.affected_ids) & grouped_ids():
                raise ValueError('The Timeline changed while reviewing the later datum.')
            if plan.advanced_surface is not None and set(plan.advanced_surface.affected_ids) & grouped_ids():
                raise ValueError('The Timeline changed while reviewing the later surface.')
            manager.install_parametric_graph(plan.graph, allow_empty=True, preserve_camera=True,
                                             component_sketch_redefinition=sketch_id if occurrence is not None else None)
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return False
        self.report_status(translate('The unavailable sketch support was replaced and its dependent geometry rebuilt.'
                                     if plan.restored_lost_support else 'Sketch plane redefined. Live geometry was reprojected.'
                                     if plan.reprojected_links else
                                     'Sketch plane redefined. Local geometry and constraints were retained.'))
        return True

    def edit_project_sketch(self, feature):
        manager = self.action_manager
        if feature.kind == 'spatial_sketch':
            self.open_spatial_sketch(feature)
            return
        if feature.kind == 'planar_sketch':
            manager.start_history_sketch(feature.id)
            self.action_manager_ui.activate_scetch_mode(self.tool_tabs, 'sketch')
            return
        if feature.kind != 'rectangle_sketch':
            return
        graph = manager.parametric_graph
        dialog = QtWidgets.QDialog(self.window)
        dialog.setWindowTitle('Edit Sketch')
        form = QtWidgets.QFormLayout(dialog)
        parameters = feature.parameters
        dimensions = {}
        for key, label in (('width', 'Width'), ('height', 'Height')):
            field = QtWidgets.QLineEdit(str(parameters[key]), dialog)
            form.addRow(label, field)
            dimensions[key] = field
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel, parent=dialog)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if self.panel_inputs.exec_dialog(dialog) != QtWidgets.QDialog.Accepted:
            return
        if manager.parametric_graph is not graph:
            raise ValueError('The model changed while editing the sketch.')
        candidate = FeatureGraph.from_data(graph.to_data())
        parameters.update({key: field.text().strip() for key, field in dimensions.items()})
        candidate.edit(feature.id, parameters=parameters)
        manager.install_parametric_graph(candidate, allow_empty=True)

    def open_spatial_sketch(self, feature=None):
        from UI.model.assembly_context import CONTEXT_CURVE_METHODS

        manager = self.action_manager
        if feature is not None and feature.parameters.get('method') in CONTEXT_CURVE_METHODS:
            self.report_status('Refresh this assembly context curve from its source assembly.')
            return
        if manager.sketch_editing or manager.pending_sketch or manager.selecting_sketch_plane:
            self.report_status('Finish the active sketch before opening a 3D sketch.')
            return
        if manager.current_part is not None and manager.parametric_graph is None:
            self.report_status('Convert the snapshot model to parametric before adding a 3D sketch.')
            return
        try:
            self.show_scene_operation(SpatialSketchDialog(manager, self.window, feature=feature), '3D Sketch')
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))

    def open_path_pattern(self, *, editing=None):
        return self.open_body_pattern('path', editing=editing) is not None

    def open_body_pattern(self, layout, *, editing=None):
        from UI.main.body_pattern_dialog import BodyPatternDialog, TITLES

        manager = self.action_manager
        if not self._direct_model_allowed() or getattr(manager, 'active_component_occurrence', None) is not None:
            self.report_status('Activate Root and finish the current operation before patterning bodies.')
            return None
        graph = manager.parametric_graph
        if graph is None or graph.latest_solid_id is None or manager.current_part is None:
            self.report_status('Create a parametric solid before starting a body pattern.')
            return None
        if editing is not None and (editing.id not in graph.results or editing not in graph.features):
            return None
        translate = getattr(getattr(self, 'shell_language', None), 'text', None)
        source_id = editing.input_id if editing is not None else graph.latest_solid_id
        shape = graph.results.get(source_id)
        names = graph.body_names.get(source_id, ())
        browser = getattr(self, 'model_browser', None)
        labels = {}
        if shape is not None and browser is not None:
            labels = {names[index]: entry['name'] for index, entry in
                      browser._resolved_body_labels(list(shape.solids()), names).items()
                      if index < len(names) and names[index] is not None}
        try:
            dialog = BodyPatternDialog(manager, layout, self.window, editing=editing, body_labels=labels,
                                       hidden_body_ids=self.hidden_extrude_body_ids() or (), translate=translate)
            self.show_scene_operation(dialog, TITLES[layout])
            return dialog
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return None

    def open_native_emboss(self, *, editing=None):
        from UI.main.native_emboss_dialog import NativeEmbossDialog

        manager = self.action_manager
        if not self._direct_model_allowed() or getattr(manager, 'active_component_occurrence', None) is not None:
            self.report_status('Activate Root and finish the active operation before using Emboss.')
            return None
        try:
            translate = getattr(getattr(self, 'shell_language', None), 'text', None)
            dialog = NativeEmbossDialog(manager, self.window, editing=editing,
                                       hidden_body_ids=self.hidden_extrude_body_ids() or (), translate=translate)
            self.show_scene_operation(dialog, 'Emboss')
            return dialog
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return None

    def open_entity_mirror(self, *, editing=None):
        from UI.main.entity_mirror_dialog import EntityMirrorDialog

        manager = self.action_manager
        if not self._direct_model_allowed() or getattr(manager, 'active_component_occurrence', None) is not None:
            self.report_status('Activate Root and finish the active operation before using Mirror.')
            return None
        try:
            translate = getattr(getattr(self, 'shell_language', None), 'text', None)
            selection = [identity for kind, identity in manager.project_selection.keys() if kind in ('datum', 'body')]
            timeline = getattr(self, 'timeline_widget', None)
            if timeline is not None:
                selection.extend(item.data(QtCore.Qt.UserRole) for item in timeline.selectedItems()
                                 if isinstance(item.data(QtCore.Qt.UserRole), str))
            dialog = EntityMirrorDialog(manager, self.window, editing=editing, selection=selection,
                                       hidden_body_ids=self.hidden_extrude_body_ids() or (), translate=translate)
            self.show_scene_operation(dialog, 'Mirror selected objects')
            return dialog
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return None

    def open_construction_pattern(self, *, editing=None):
        from UI.main.construction_pattern_dialog import ConstructionPatternDialog

        manager = self.action_manager
        if not self._direct_model_allowed() or getattr(manager, 'active_component_occurrence', None) is not None:
            self.report_status('Activate Root and finish the active operation before patterning construction objects.')
            return None
        try:
            translate = getattr(getattr(self, 'shell_language', None), 'text', None)
            selection = [identity for kind, identity in manager.project_selection.keys() if kind == 'datum']
            dialog = ConstructionPatternDialog(manager, self.window, editing=editing, selection=selection,
                                               translate=translate)
            self.show_scene_operation(dialog, 'Construction Pattern')
            return dialog
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return None

    def open_face_pattern(self, *, editing=None):
        from UI.main.face_pattern_dialog import FacePatternDialog

        manager = self.action_manager
        if not self._direct_model_allowed() or getattr(manager, 'active_component_occurrence', None) is not None:
            self.report_status('Activate Root and finish the current operation before patterning faces.')
            return None
        translate = getattr(getattr(self, 'shell_language', None), 'text', None)
        try:
            dialog = FacePatternDialog(manager, self.window, editing=editing,
                                       hidden_body_ids=self.hidden_extrude_body_ids() or (), translate=translate)
            self.show_scene_operation(dialog, dialog.windowTitle())
            return dialog
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return None

    def open_feature_pattern(self, *, feature=None, single=False):
        from UI.main.ordered_feature_pattern_dialog import OrderedFeaturePatternDialog

        manager = self.action_manager
        if manager.parametric_graph is None or manager.current_part is None:
            self.report_status('Create a parametric solid operation before starting a feature pattern.')
            return None
        if not self._direct_model_allowed() or getattr(manager, 'active_component_occurrence', None) is not None:
            self.report_status('Activate Root and finish the active operation before patterning features.')
            return None
        try:
            if single or feature is not None and 'ordered_pattern' not in feature.parameters:
                dialog = FeaturePatternDialog(manager, self.window, feature=feature)
            else:
                timeline = getattr(self, 'timeline_widget', None)
                selection = [item.data(QtCore.Qt.UserRole) for item in timeline.selectedItems()
                             if isinstance(item.data(QtCore.Qt.UserRole), str)] if timeline is not None else []
                translate = getattr(getattr(self, 'shell_language', None), 'text', None)
                dialog = OrderedFeaturePatternDialog(manager, self.window, editing=feature, selection=selection,
                    hidden_body_ids=self.hidden_extrude_body_ids() or (), translate=translate,
                    open_single=lambda: self.open_feature_pattern(single=True))
            self.show_scene_operation(dialog, 'Feature Pattern')
            return dialog
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return None

    def add_viewport_navigation(self):
        navigation = self.navigation = ViewportNavigation(self.viewport)
        self.navigation_modes = {}
        self.orbit_menu = QtWidgets.QMenu('Orbit options', navigation)
        self.orbit_menu.aboutToShow.connect(self.refresh_orbit_menu)
        orbit_group = QtGui.QActionGroup(self.orbit_menu)
        orbit_group.setExclusive(True)
        self.orbit_options = {}
        for constrained, title in ((False, 'Free Orbit'), (True, 'Constrained Orbit')):
            action = self.orbit_menu.addAction(title)
            action.setCheckable(True)
            orbit_group.addAction(action)
            action.triggered.connect(lambda _checked=False, value=constrained: self.change_orbit_style(value))
            self.orbit_options[constrained] = action
        self.orbit_menu.addSeparator()
        self.orbit_set_action = self.orbit_menu.addAction('Set Orbit Center', lambda: self.set_navigation_mode('orbit_center'))
        self.orbit_reset_action = self.orbit_menu.addAction('Reset Orbit Center',
                                                           lambda: self.mouse_navigation.set_orbit_center())
        self.navigation_modes['orbit'] = navigation.add_control(
            'orbit', 'nav_orbit', 'Orbit', checkable=True, menu=self.orbit_menu,
            callback=lambda checked: self.set_navigation_mode('orbit' if checked else None))
        self.navigation_modes['look_at'] = navigation.add_control(
            'look_at', 'nav_look', 'Look At', checkable=True,
            callback=self.toggle_look_at, tooltip='View a planar object straight on')
        for mode, icon, title in (('pan', 'nav_pan', 'Pan'), ('zoom', 'nav_zoom', 'Zoom')):
            self.navigation_modes[mode] = navigation.add_control(
                mode, icon, title, checkable=True, tooltip=f'{title} with left mouse button',
                callback=lambda checked, mode=mode: self.set_navigation_mode(mode if checked else None))
        self.fit_option = 'fit'
        self.fit_menu = QtWidgets.QMenu('Fit / Zoom Window', navigation)
        self.fit_menu.aboutToShow.connect(self.refresh_fit_menu)
        self.fit_options = {}
        fit_group = QtGui.QActionGroup(self.fit_menu)
        for option, icon, label in (('fit', 'fit', 'Fit'), ('zoom_window', 'nav_window', 'Zoom Window')):
            action = self.fit_menu.addAction(tool_icon(icon), label)
            action.setCheckable(True)
            fit_group.addAction(action)
            action.triggered.connect(lambda _checked=False, key=option: self.run_fit_option(key))
            self.fit_options[option] = action
        self.fit_button = navigation.add_control('fit', 'fit', 'Fit', menu=self.fit_menu,
                                                callback=self.run_recent_fit_option)
        self.refresh_fit_menu()
        navigation.add_control('display', 'nav_display', 'Display Settings',
                               menu=self.view_menu, section=True, above=True)
        self.navigation_grid_menu = QtWidgets.QMenu('Grid and Snaps', navigation)
        navigation.add_control('grid', 'grid', 'Grid and Snaps', menu=self.navigation_grid_menu)
        self.viewport_layout_menu = QtWidgets.QMenu('Viewports', navigation)
        navigation.add_control('viewports', 'nav_viewports', 'Viewports', menu=self.viewport_layout_menu)
        navigation.reposition()

    def add_navigation_snap_actions(self):
        menu = self.navigation_grid_menu
        manager = self.action_manager
        bindings = [('Snap to Grid', 'snap_to_grid'), ('Snap to points and intersections', 'snap_to_points')]
        actions = []
        for label, attribute in bindings:
            action = menu.addAction(label)
            action.setCheckable(True)
            action.toggled.connect(lambda value, attribute=attribute: self.set_navigation_snap(attribute, value))
            actions.append((action, attribute))

        def sync():
            for action, attribute in actions:
                with QtCore.QSignalBlocker(action):
                    action.setChecked(getattr(manager, attribute))

        menu.aboutToShow.connect(sync)

    def set_sketch_grid_step(self, value):
        controls = getattr(self, 'view_controls', None)
        if controls is None:
            self.action_manager.set_grid_step(value)
        else:
            controls.apply_sketch_increment(value)
            self.update_tool_state()

    def set_navigation_snap(self, attribute, value):
        setattr(self.action_manager, attribute, value)
        self.update_tool_state()

    def run_recent_fit_option(self):
        if self.fit_option == 'zoom_window' and self.mouse_navigation.mode == 'zoom_window':
            self.set_navigation_mode(None)
        else:
            self.run_fit_option(self.fit_option)

    def run_fit_option(self, option):
        self.fit_option = option
        if option == 'zoom_window':
            self.set_navigation_mode('zoom_window')
        else:
            self.set_navigation_mode(None)
            self.command_actions['fit'].trigger()
        self.refresh_fit_menu()

    def refresh_fit_menu(self):
        for option, action in self.fit_options.items():
            action.setChecked(self.fit_option == option)
        action = self.fit_button.defaultAction()
        if self.fit_option == 'fit':
            label, tip, icon = 'Fit', 'Zoom to fit (F6)', 'fit'
        else:
            label, tip, icon = 'Zoom Window', 'Drag a rectangle in the canvas to zoom', 'nav_window'
        self._set_navigation_presentation(self.fit_button, action, label, tip)
        action.setIcon(tool_icon(icon))
        active = getattr(getattr(self, 'mouse_navigation', None), 'mode', None) == 'zoom_window'
        if self.fit_button.property('navigationActive') != active:
            self.fit_button.setProperty('navigationActive', active)
            self.fit_button.style().unpolish(self.fit_button)
            self.fit_button.style().polish(self.fit_button)

    def _set_navigation_presentation(self, button, action, name, tooltip):
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda text: text)
        label = translate(name)
        action.setText(label)
        action.setProperty('shellOriginal', name)
        action.setProperty('shellDisplay', label)
        action.setToolTip(translate(tooltip))
        button.setAccessibleName(label)

    def refresh_orbit_menu(self):
        mouse = self.mouse_navigation
        for constrained, action in self.orbit_options.items():
            action.setChecked(mouse.constrain_orbit == constrained)
        self.orbit_set_action.setEnabled(not self.action_manager.sketch_editing)
        self.orbit_reset_action.setEnabled(mouse.orbit_center is not None)
        self.sync_orbit_presentation()

    def sync_orbit_presentation(self):
        style = 'Constrained Orbit' if self.mouse_navigation.constrain_orbit else 'Free Orbit'
        button = self.navigation_modes['orbit']
        self._set_navigation_presentation(button, button.defaultAction(), style, 'Drag to orbit the model')

    def change_orbit_style(self, constrained):
        self.mouse_navigation.constrain_orbit = constrained
        self.preferences['constrain_orbit'] = constrained
        self.settings.setValue('preferences/constrain_orbit', constrained)
        self.sync_orbit_presentation()
        self.report_status('Constrained Orbit' if constrained else 'Free Orbit')

    def reset_workspace_layout(self):
        if (toggle := getattr(self, 'data_panel_toggle', None)) is not None:
            toggle.setChecked(False)
        self.browser_toggle.setChecked(True)
        self.browser_panel.title.setChecked(True)
        self.browser_panel.user_width = 272
        self.settings.setValue('layout/browser_width', 272)
        self.browser_panel.reposition()
        self.browser_panel.search_toggle.setChecked(False)
        self.browser_panel.search.clear()
        if (panels := getattr(self, 'viewport_panels', None)) is not None:
            panels.reset()
        else:
            self.navigation.setVisible(True)
            self.navigation_cube.setVisible(True)
        self.set_navigation_mode(None)
        self.operation_title.setChecked(True)
        self.update_tool_state()

    def set_navigation_mode(self, mode):
        if mode in ('orbit', 'orbit_center') and self.action_manager.sketch_editing:
            self.report_status('Finish the sketch before changing the viewing direction.')
            mode = None
        self.mouse_navigation.set_mode(mode)
        self.sync_navigation_mode(mode)
        if mode == 'orbit_center':
            self.mouse_navigation.choose_orbit_center()
        elif mode == 'zoom_window':
            self.plotter.setFocus()
            self.report_status('Drag a rectangle in the canvas to zoom. Press Escape to cancel.')

    def sync_navigation_mode(self, mode):
        for key, button in self.navigation_modes.items():
            action = button.defaultAction()
            if action is not None:
                action.setChecked(mode == key)
            else:
                button.setChecked(mode == key)
        if hasattr(self, 'fit_button'):
            self.refresh_fit_menu()
        if hasattr(self, 'navigation'):
            self.navigation.sync_overflow_indicator()

    def toggle_navigation(self):
        if (panels := getattr(self, 'viewport_panels', None)) is not None:
            panels.toggle('navigation')
        else:
            self.navigation.setVisible(self.navigation.isHidden())
        
    def setup_cad_viewport(self):
        self.plotter.set_background("#CECECE", top="#CECECE")
        # Intersecting translucent datum planes must be composited per pixel;
        # sorting whole plane actors makes them appear cut at their crossings.
        self.plotter.renderer.SetUseDepthPeeling(True)
        self.plotter.renderer.SetMaximumNumberOfPeels(8)
        self.plotter.renderer.SetOcclusionRatio(0.0)
        self.camera_transition = CameraTransition(
            self.viewport, self.plotter, self.action_manager,
            allow_sketch_navigation=lambda: cube_navigation_allowed(self))
        self.navigation_cube = NavigationCube(self.viewport, self.plotter.camera,
                                              lambda: self.run_cube_navigation('home'))
        self.bind_cube_navigation()
        def navigation_footprint():
            cube = self.navigation_cube
            return (0, 0) if cube.isHidden() else (cube.width() + 8, cube.height() + 8)

        self.operation_panel.navigation_size = navigation_footprint
        self.navigation_cube.sizeChanged.connect(self.operation_panel.queue_reposition)
        self.navigation_cube.sizeChanged.connect(self.sketch_palette.reposition)
        self.operation_panel.queue_reposition()

        axes = self.plotter.add_axes_at_origin(labels_off=True, line_width=2)
        self.model_origin_axes = axes
        axes.SetNormalizedShaftLength(.9, .9, .9)
        axes.SetNormalizedTipLength(.1, .1, .1)
        axes.PickableOff()

        from UI.main.canvas_environment import modeling_lights
        self.theme_lights = modeling_lights(self.plotter.renderer)
        self.plotter.enable_parallel_projection()
        orientation = self.preferences.get('modeling_orientation', DEFAULT_MODELING_ORIENTATION)
        self.set_document_orientation(orientation)
        view_isometric(self.plotter, orientation)

    def show_scene_context_menu(self, position):
        if (gesture := getattr(self, 'marking_gesture', None)) is not None and gesture.enabled():
            gesture.open_menu(position)

    def edit_sketch_offset_distance(self, offset_id):
        from UI.main.sketch_tool_settings import EditOffsetDistancePanel
        from UI.model.sketch_offset_edit_session import SketchOffsetEditSession

        manager = self.action_manager
        if not manager.sketch_editing or manager.active_tool is not None or manager.sketch_modifier is not None:
            return False
        try:
            session = SketchOffsetEditSession(manager, offset_id)
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return False
        panel = EditOffsetDistancePanel(session, self.stop_sketch_modifier)
        manager.sketch_modifier = session
        manager.set_history_selection([('offset', offset_id)], render=False)
        self.show_sketch_modifier_panel(panel)
        panel.refresh()
        panel.distance.setFocus()
        panel.distance.selectAll()
        return True

    def edit_fit_tangent(self, index, end, *, precise=False, interior=False, periodic=False):
        from UI.model.sketch_fit_tangent import tangent_graph, tangent_source
        from UI.model.sketch_fit_tangent_session import HANDLE_SCALE, commit_tangent
        from UI.model.sketch_fit_interior import interior_tangent_graph, interior_source
        from UI.model.sketch_fit_periodic_tangent import periodic_tangent_graph, periodic_tangent_source
        from UI.model.sketch_fit_geometry import local_fit_curve
        from UI.model.document_units import LENGTH_UNITS

        manager = self.action_manager
        try:
            if not precise:
                if periodic:
                    manager.start_sketch_fit_tangent(index, end, periodic=True)
                else:
                    manager.start_sketch_fit_tangent(index, end, interior=interior)
                return True
            manager._prepare_named_sketch()
            graph, sketch_id = manager.history_edit_graph, manager.history_edit_id
            if periodic:
                _, entity, base, _ = periodic_tangent_source(graph, sketch_id, index, end)
                station, sign = base.x[end], 1.
            elif interior:
                _, entity, base, _ = interior_source(graph, sketch_id, index, end)
                station, sign = base.x[end], 1.
            else:
                _, entity, base = tangent_source(graph, sketch_id, index, end)
                station, sign = base.x[0 if end == 0 else -1], 1. if end == 0 else -1.
            curve = local_fit_curve(base(base.x[:-1] if periodic else base.x), entity)
            dx, dy = sign * curve(station, 1)
            angle = float(np.degrees(np.arctan2(dy, dx)))
            unit = manager.document_units
            scale = LENGTH_UNITS[unit]
            length = float(np.hypot(dx, dy)) * HANDLE_SCALE / scale
            panel = QtWidgets.QDialog()
            panel.setWindowTitle('Tangent Handle')
            layout = QtWidgets.QFormLayout(panel)
            direction = QtWidgets.QDoubleSpinBox()
            direction.setObjectName('tangentDirection')
            direction.setDecimals(8)
            direction.setRange(-360., 360.)
            direction.setValue(angle)
            layout.addRow('Direction (degrees)', direction)
            extent = QtWidgets.QDoubleSpinBox()
            extent.setObjectName('tangentLength')
            extent.setDecimals(8)
            extent.setRange(1e-8, 1e6)
            extent.setValue(length)
            layout.addRow(f'Length ({unit})', extent)
            buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
            buttons.accepted.connect(panel.accept)
            buttons.rejected.connect(panel.reject)
            layout.addRow(buttons)
            initial = direction.value(), extent.value()
            if self.panel_inputs.exec_dialog(panel) != QtWidgets.QDialog.Accepted:
                return False
            angle, length = direction.value(), extent.value()
            if (angle, length) == initial:
                return True
            if manager.history_edit_graph is not graph or manager.history_edit_id != sketch_id:
                raise ValueError('The sketch changed. Select the fit point again.')
            radians = np.radians(angle)
            derivative = sign * scale * length / HANDLE_SCALE * np.array([np.cos(radians), np.sin(radians)])
            edit = periodic_tangent_graph if periodic else interior_tangent_graph if interior else tangent_graph
            commit_tangent(manager, graph, edit(graph, sketch_id, index, end, derivative),
                           interior=interior, periodic=periodic)
            return True
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return False

    def remove_spline_fit_point(self, index, name):
        from UI.model.sketch_fit_insert import remove_fit_point

        manager = self.action_manager
        if not manager.sketch_editing or manager.active_tool is not None or manager.sketch_modifier is not None:
            return False
        graph, sketch_id = manager.history_edit_graph, manager.history_edit_id
        if graph is None:
            return False
        try:
            candidate = remove_fit_point(graph, sketch_id, index, name)
            return self.preview_sketch_spline_refit(graph, sketch_id, candidate, ('entity', index),
                'Remove Spline Fit Point…', 'Remove this point and keep the previewed spline?', 'Fit point removed.')
        except (ValueError, RuntimeError) as error:
            manager.status_callback(str(error))
            return False

    def deactivate_spline_tangent(self, index, end, point, *, interior=False, periodic=False):
        from UI.model.sketch_fit_tangent import remove_tangent_handle
        from UI.model.sketch_fit_interior import interior_tangent_graph
        from UI.model.sketch_fit_periodic_tangent import periodic_tangent_graph

        manager = self.action_manager
        if not manager.sketch_editing or manager.active_tool is not None or manager.sketch_modifier is not None:
            return False
        graph, sketch_id = manager.history_edit_graph, manager.history_edit_id
        if graph is None:
            return False
        try:
            if periodic:
                candidate = periodic_tangent_graph(graph, sketch_id, index, end, remove=True)
            elif interior:
                candidate = interior_tangent_graph(graph, sketch_id, index, end, remove=True)
            else:
                candidate = remove_tangent_handle(graph, sketch_id, index, end)
            return self.preview_sketch_spline_refit(graph, sketch_id, candidate, ('point', point),
                'Deactivate Tangent Handle', 'Remove this tangent handle and keep the previewed spline?',
                'Tangent handle deactivated.')
        except (ValueError, RuntimeError) as error:
            manager.status_callback(str(error))
            return False

    def edit_fit_curvature(self, index, station, point, *, remove=False, drag=False, periodic=False):
        from UI.model.document_units import LENGTH_UNITS
        from UI.model.sketch_fit_curvature import current_fit_curvature, fit_curvature_graph
        from UI.model.sketch_fit_periodic_curvature import current_periodic_curvature, periodic_curvature_graph

        curve_edit = periodic_curvature_graph if periodic else fit_curvature_graph
        read_curvature = current_periodic_curvature if periodic else current_fit_curvature
        manager = self.action_manager
        graph, sketch_id = manager.history_edit_graph, manager.history_edit_id
        if (not manager.sketch_editing or manager.active_tool is not None
                or manager.sketch_modifier is not None or graph is None):
            return False
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda text: text)
        try:
            if drag:
                if periodic:
                    manager.start_sketch_fit_curvature(index, station, periodic=True)
                else:
                    manager.start_sketch_fit_curvature(index, station)
                return True
            if remove:
                candidate = curve_edit(graph, sketch_id, index, station, remove=True)
                return self.preview_sketch_spline_refit(graph, sketch_id, candidate, ('point', point),
                    'Remove Curvature Target…', 'Keep the spline without this curvature target?',
                    'Spline curvature target removed.')
            current = read_curvature(graph, sketch_id, index, station)
            unit = manager.document_units
            scale = LENGTH_UNITS[unit]
            title = 'Set Fit-Point Curvature…'
            text, accepted = self.panel_inputs.getText(
                self.window, translate(title), translate('Signed curvature (1/{unit}):').format(unit=unit),
                text=f'{current * scale:.12g}')
            if not accepted or manager.history_edit_graph is not graph or manager.history_edit_id != sketch_id:
                return False
            try:
                curvature = float(text.strip().replace(',', '.')) / scale
            except ValueError:
                raise ValueError('Enter a numeric curvature value.') from None
            candidate = curve_edit(graph, sketch_id, index, station, curvature)
            return self.preview_sketch_spline_refit(graph, sketch_id, candidate, ('point', point),
                title, 'Keep the previewed curvature? Fit points and tangent directions stay fixed.',
                'Spline curvature updated.')
        except (ValueError, RuntimeError) as error:
            manager.status_callback(translate(str(error)))
            return False

    def toggle_spline_closed(self, index):
        from UI.model.sketch_fit_periodic import toggle_fit_spline_closed

        manager = self.action_manager
        if not manager.sketch_editing or manager.active_tool is not None or manager.sketch_modifier is not None:
            return False
        graph, sketch_id = manager.history_edit_graph, manager.history_edit_id
        if graph is None:
            return False
        try:
            candidate = toggle_fit_spline_closed(graph, sketch_id, index)
            closed = candidate.results[sketch_id].entities[index].get('fit_closed', False)
            return self.preview_sketch_spline_refit(graph, sketch_id, candidate, ('entity', index),
                'Close Fit Spline…' if closed else 'Open Fit Spline…', 'Keep the previewed spline?',
                'Fit spline closed.' if closed else 'Fit spline opened.')
        except (ValueError, RuntimeError) as error:
            manager.status_callback(str(error))
            return False

    def edit_sketch_conic_rho(self, index, *, drag=False):
        from UI.model.sketch_conic import conic_rho_source, conic_type, set_conic_rho

        manager = self.action_manager
        graph, sketch_id = manager.history_edit_graph, manager.history_edit_id
        if not manager.sketch_editing or manager.active_tool is not None or manager.sketch_modifier is not None or graph is None:
            return False
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda text: text)
        try:
            if drag:
                manager.start_sketch_conic_rho(index)
                return True
            _, _, _, _, expression = conic_rho_source(graph, sketch_id, index)
            title = 'Conic Rho'
            entered, ok = self.panel_inputs.getText(
                self.window, translate(title), translate('Rho between 0 and 1'), text=expression)
            if not ok or manager.history_edit_graph is not graph or manager.history_edit_id != sketch_id:
                return False
            candidate = set_conic_rho(graph, sketch_id, index, entered)
            if candidate is graph:
                return False
            _, _, _, rho, _ = conic_rho_source(candidate, sketch_id, index)
            prompt = translate('Rho {rho}: {shape}. Keep the previewed curve?').format(
                rho=f'{rho:.8g}', shape=translate(conic_type(rho)))
            return self.preview_sketch_spline_refit(graph, sketch_id, candidate, ('entity', index),
                title, prompt, 'Conic Rho updated.')
        except (ValueError, RuntimeError) as error:
            manager.status_callback(translate(str(error)))
            return False

    def change_sketch_blend_continuity(self, index, mode):
        from UI.model.sketch_curve_blend import set_blend_continuity

        manager = self.action_manager
        graph, sketch_id = manager.history_edit_graph, manager.history_edit_id
        if not manager.sketch_editing or manager.active_tool is not None or manager.sketch_modifier is not None or graph is None:
            return False
        try:
            candidate = set_blend_continuity(graph, sketch_id, index, mode)
            return self.preview_sketch_spline_refit(graph, sketch_id, candidate, ('entity', index),
                'Change Blend Continuity…', 'Keep the previewed transition and both source curves?',
                'Blend continuity updated.')
        except (ValueError, RuntimeError) as error:
            manager.status_callback(str(error))
            return False

    def inspect_sketch_blend(self, index):
        from UI.model.document_units import LENGTH_UNITS
        from UI.model.sketch_curve_blend import inspect_blend_continuity

        manager = self.action_manager
        graph, sketch_id = manager.history_edit_graph, manager.history_edit_id
        if not manager.sketch_editing or graph is None or sketch_id not in graph.results:
            return False
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda text: text)
        try:
            _, reports = inspect_blend_continuity(graph.results[sketch_id], index)
            unit = manager.document_units
            scale = LENGTH_UNITS[unit]
            lines = [translate('End {end}: gap {gap} {unit}, tangent angle {angle}°, curvature difference {curve}')
                     .format(end=i, gap=f'{report.gap_mm/scale:.3g}', unit=unit,
                             angle=f'{report.tangent_angle_deg:.3g}',
                             curve=(translate('not available') if report.curvature_error_per_mm is None
                                    else f'{report.curvature_error_per_mm*scale:.3g} 1/{unit}'))
                     for i, report in enumerate(reports, 1)]
            QtWidgets.QMessageBox.information(self.window, translate('Blend Continuity'), '\n'.join(lines))
            return True
        except (ValueError, RuntimeError) as error:
            manager.status_callback(str(error))
            return False

    def refine_sketch_control_spline(self, index, *, degree=None):
        from UI.model.sketch_control_refine import refine_control_graph

        manager = self.action_manager
        if not manager.sketch_editing or manager.active_tool is not None or manager.sketch_modifier is not None:
            return False
        try:
            if degree is None:
                manager.start_control_knot_insert(index)
                return True
            graph, sketch_id = manager.history_edit_graph, manager.history_edit_id
            if graph is None:
                return False
            candidate = refine_control_graph(graph, sketch_id, index, degree=degree)
            return self.preview_sketch_spline_refit(graph, sketch_id, candidate, ('entity', index),
                'Increase Spline Degree…', 'Keep the refined control frame and unchanged curve?',
                'Spline degree increased without changing the curve.')
        except (ValueError, RuntimeError) as error:
            manager.status_callback(str(error))
            return False

    def reduce_sketch_control_spline(self, index):
        from UI.model.document_units import LENGTH_UNITS
        from UI.model.sketch_control_reduce import reduce_control_graph
        from UI.model.sketch_control_refine import control_refinement_source

        manager = self.action_manager
        graph, sketch_id = manager.history_edit_graph, manager.history_edit_id
        if (not manager.sketch_editing or manager.active_tool is not None
                or manager.sketch_modifier is not None or graph is None):
            return False
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda text: text)
        title = 'Reduce Spline Degree…'
        unit = manager.document_units
        scale = LENGTH_UNITS[unit]
        try:
            control_refinement_source(graph, sketch_id, index)
            text, accepted = self.panel_inputs.getText(
                self.window, translate(title), translate('Maximum allowed deviation ({unit}):').format(unit=unit),
                text=f'{.05 / scale:.8g}')
            if not accepted or manager.history_edit_graph is not graph or manager.history_edit_id != sketch_id:
                return False
            try:
                tolerance = float(text.strip().replace(',', '.')) * scale
            except ValueError:
                raise ValueError('Enter a numeric deviation limit.') from None
            candidate, bound = reduce_control_graph(graph, sketch_id, index, tolerance)
            prompt = translate(
                'The cubic approximation keeps both endpoints and their tangents.\n'
                'Conservative deviation bound: {value} {unit}. Keep the previewed curve?'
            ).format(value=f'{bound / scale:.6g}', unit=unit)
            return self.preview_sketch_spline_refit(graph, sketch_id, candidate, ('entity', index),
                title, prompt, 'Spline degree reduced to 3.')
        except (ValueError, RuntimeError) as error:
            manager.status_callback(translate(str(error)))
            return False

    def preview_sketch_spline_refit(self, graph, sketch_id, candidate, selection, title, prompt, status):
        manager = self.action_manager
        if candidate is graph:
            return False
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda text: text)
        palette = getattr(self, 'sketch_palette', None)
        comb = getattr(palette, 'curvature_comb', None)
        overlay = comb.overlay.actor if comb is not None else None
        visible = bool(overlay is not None and overlay.GetVisibility())
        if visible:
            overlay.VisibilityOff()
        try:
            manager.render_history_sketch(candidate)
            accepted = QtWidgets.QMessageBox.question(
                self.window, translate(title), translate(prompt),
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                QtWidgets.QMessageBox.No) == QtWidgets.QMessageBox.Yes
        finally:
            if visible:
                overlay.VisibilityOn()
            if manager.history_edit_graph is graph and manager.history_edit_id == sketch_id:
                manager.render_history_sketch()
        if not accepted or manager.history_edit_graph is not graph or manager.history_edit_id != sketch_id:
            return False
        manager.record_sketch_constraint_change(candidate)
        manager.history_edit_graph = candidate
        manager.set_history_selection([selection], render=False)
        manager.render_history_sketch()
        manager.sketch_activity_callback()
        manager.status_callback(translate(status))
        return True

    def add_sketch_context_items(self, menu):
        manager = self.action_manager
        selection = manager.history_selection
        if selection is not None and selection[0] == 'mirror':
            menu.addAction('Edit Sketch Mirror…', lambda: self.sketch_tools.edit_mirror(selection[1]))
            return
        if selection is not None and selection[0] == 'pattern':
            from UI.model.sketch_pattern import sketch_pattern_entry

            pattern_id = selection[1]
            try:
                entry = sketch_pattern_entry(manager.history_edit_graph, manager.history_edit_id, pattern_id)
            except ValueError:
                return
            if entry['kind'] == 'circular':
                menu.addAction('Edit Circular Pattern…', lambda: self.sketch_tools.edit_circular(pattern_id))
            else:
                menu.addAction('Edit Rectangular Pattern…', lambda: self.sketch_tools.edit_rectangular(pattern_id))
            return
        if selection is not None and selection[0] == 'corner':
            from UI.model.sketch_corners import corner_entry
            key = selection[1]
            try:
                _, _, entry = corner_entry(manager.history_edit_graph, manager.history_edit_id, key)
            except ValueError:
                return
            label = 'Edit sketch fillet…' if entry['kind'] == 'fillet' else 'Edit sketch chamfer…'
            menu.addAction(label, lambda: self.sketch_tools.edit_corner(key))
            menu.addAction('Remove corner', lambda: manager.remove_sketch_corner(key))
            return
        if selection is not None and selection[0] == 'offset':
            offset_id = selection[1]
            params = next(item.parameters for item in manager.history_edit_graph.features if item.id == manager.history_edit_id)
            entry = next((item for item in params.get('offsets', ()) if item['id'] == offset_id), {})
            if entry:
                label = 'Edit two-sided offset distance…' if entry.get('both_sides') else 'Edit offset distance…'
                menu.addAction(label, lambda: self.edit_sketch_offset_distance(offset_id))
            menu.addAction('Break offset link', lambda: manager.unlink_sketch_offset(offset_id))
            return
        if any(kind == 'constraint' for kind, _ in manager.history_selection_items):
            menu.addAction('Delete selected constraints', lambda: manager.delete_history_constraints())
            if selection[0] == 'constraint':
                index = selection[1]
                if len(manager.history_selection_items) == 1 and index in manager.history_dimension_labels:
                    feature = next(item for item in manager.history_edit_graph.features
                                   if item.id == manager.history_edit_id)
                    dimension = feature.parameters['constraints'][index]
                    driven = dimension.get('driven', False)
                    menu.addAction('Edit dimension', lambda: self.edit_scene_dimension(index=index))
                    from UI.model.sketch_dimensions import RADIAL_COUNTERPART, radial_display_kind
                    if (counterpart := RADIAL_COUNTERPART.get(radial_display_kind(dimension))) is not None:
                        tr = getattr(getattr(self, 'shell_language', None), 'text', str)
                        label = tr('Show as Diameter' if counterpart.endswith('diameter') else 'Show as Radius')
                        graph, identity = manager.history_edit_graph, manager.history_edit_id
                        menu.addAction(label, lambda: manager.convert_history_radial_dimension(
                            index, expected_graph=graph, expected_sketch=identity))
                    if dimension['kind'] == 'angle':
                        tr = getattr(getattr(self, 'shell_language', None), 'text', str)
                        graph, identity = manager.history_edit_graph, manager.history_edit_id
                        from UI.model.sketch_dimensions import ANGULAR_LABEL_ADJACENT
                        menu.addAction(tr('Move to Opposite Sector'), lambda: manager.move_history_angle_to_opposite_sector(
                            index, expected_graph=graph, expected_sketch=identity))
                        label = tr('Show Original Sector' if dimension.get(ANGULAR_LABEL_ADJACENT)
                                   else 'Show Supplementary Sector')
                        menu.addAction(label, lambda: manager.move_history_angle_to_opposite_sector(
                            index, expected_graph=graph, expected_sketch=identity, adjacent=True))
                    if driven:
                        menu.addAction('Name reference parameter',
                                       lambda: self.edit_scene_dimension(index=index, name=True))
                    menu.addAction('Toggle Driving' if driven else 'Toggle Driven',
                                   lambda: manager.toggle_history_dimension_mode(index))
                return
        if any(kind in ('point', 'entity') for kind, _ in manager.history_selection_items):
            menu.addAction('Move / Copy', self.start_sketch_move_command)
        if manager.selected_sketch_links():
            from UI.model.legacy_cylinder_rail_review import legacy_cylinder_rail_candidates
            from UI.model.sketch_lost_projections import lost_projections
            chosen = set(manager.selected_sketch_links())
            if len(chosen) == 1 and chosen <= set(legacy_cylinder_rail_candidates(
                    manager.history_edit_graph, manager.history_edit_id)):
                identifier, = chosen
                tr = getattr(getattr(self, 'shell_language', None), 'text', str)
                menu.addAction(tr('Lock Current Intersection Branches…'),
                               lambda key=identifier: self.review_legacy_cylinder_rail_upgrade(key))
            lost = [row for row in lost_projections(manager.history_edit_graph, manager.history_edit_id)
                    if row.identifier in chosen]
            if lost:
                identifier = lost[0].identifier
                menu.addAction('Manage Lost Projections…', lambda: self.manage_lost_projections(identifier))
                if len(lost) == len(chosen) and all(row.kind == 'component_origin' and row.can_relink for row in lost):
                    tr = getattr(getattr(self, 'shell_language', None), 'text', str)
                    menu.addAction(tr('Review Projected Origins…'), lambda: self.manage_sketch_link(relink=True))
            menu.addAction('Break Link…', lambda: self.manage_sketch_link(relink=False))
        selected_points = tuple(value for kind, value in manager.history_selection_items if kind == 'point')
        if selected_points and len(selected_points) == len(manager.history_selection_items):
            graph, sketch_id = manager.history_edit_graph, manager.history_edit_id
            if any(manager.history_point_coincidences(name) for name in selected_points):
                translate = getattr(getattr(self, 'shell_language', None), 'text', str)
                menu.addAction(translate('Delete Coincident'), lambda: manager.delete_history_point_coincidences(
                    selected_points, expected_graph=graph, expected_sketch=sketch_id))
        if selection[0] == 'link' or len(manager.history_selection_items) > 1:
            return
        if selection[0] == 'point':
            feature = next(item for item in manager.history_edit_graph.features if item.id == manager.history_edit_id)
            from UI.model.sketch_fit_insert import removable_fit_point_candidates
            from UI.model.sketch_fit_tangent import tangent_endpoints
            from UI.model.sketch_fit_interior import INTERIOR_TANGENTS, interior_point_candidates
            from UI.model.sketch_fit_curvature import FIT_CURVATURES
            from UI.model.sketch_fit_periodic_tangent import PERIODIC_FIT_TANGENTS, periodic_point_candidates
            from UI.model.sketch_fit_periodic_curvature import PERIODIC_FIT_CURVATURES
            fit_points = removable_fit_point_candidates(manager.history_edit_graph, manager.history_edit_id, selection[1])
            if len(fit_points) == 1:
                menu.addAction('Remove Spline Fit Point…',
                               lambda index=fit_points[0], name=selection[1]: self.remove_spline_fit_point(index, name))
            endpoints = tangent_endpoints(manager.history_edit_graph, manager.history_edit_id, selection[1])
            inner = interior_point_candidates(manager.history_edit_graph, manager.history_edit_id, selection[1])
            periodic = periodic_point_candidates(manager.history_edit_graph, manager.history_edit_id, selection[1])
            if len(endpoints) == 1 and not inner and not periodic:
                index, end = endpoints[0]
                active = (feature.parameters['entities'][index].get('fit_end_tangents') or [None, None])[end] is not None
                label = 'Edit Tangent Handle' if active else 'Activate Tangent Handle'
                menu.addAction(label, lambda: self.edit_fit_tangent(index, end))
                if active:
                    menu.addAction('Deactivate Tangent Handle',
                                   lambda: self.deactivate_spline_tangent(index, end, selection[1]))
                menu.addAction('Set Tangent Direction and Length…',
                               lambda: self.edit_fit_tangent(index, end, precise=True))
            if not endpoints and len(inner) == 1 and not periodic:
                index, station = inner[0]
                authored = feature.parameters['entities'][index]
                slots = authored.get(INTERIOR_TANGENTS)
                active = slots is not None and slots[station - 1] is not None
                menu.addAction('Edit Tangent Handle' if active else 'Activate Tangent Handle',
                               lambda: self.edit_fit_tangent(index, station, interior=True))
                menu.addAction('Set Tangent Direction and Length…',
                               lambda: self.edit_fit_tangent(index, station, precise=True, interior=True))
                if active:
                    menu.addAction('Deactivate Tangent Handle',
                                   lambda: self.deactivate_spline_tangent(index, station, selection[1], interior=True))
                menu.addAction('Set Fit-Point Curvature…',
                               lambda: self.edit_fit_curvature(index, station, selection[1]))
                curvatures = authored.get(FIT_CURVATURES)
                has_curvature = curvatures is not None and curvatures[station - 1] is not None
                menu.addAction('Edit Curvature Handle' if has_curvature else 'Activate Curvature Handle',
                               lambda: self.edit_fit_curvature(index, station, selection[1], drag=True))
                if has_curvature:
                    menu.addAction('Remove Curvature Target…',
                                   lambda: self.edit_fit_curvature(index, station, selection[1], remove=True))
            if not endpoints and not inner and len(periodic) == 1:
                index, station = periodic[0]
                authored = feature.parameters['entities'][index]
                slots = authored.get(PERIODIC_FIT_TANGENTS)
                active = slots is not None and slots[station] is not None
                menu.addAction('Edit Tangent Handle' if active else 'Activate Tangent Handle',
                               lambda: self.edit_fit_tangent(index, station, periodic=True))
                menu.addAction('Set Tangent Direction and Length…',
                               lambda: self.edit_fit_tangent(index, station, precise=True, periodic=True))
                if active:
                    menu.addAction('Deactivate Tangent Handle',
                                   lambda: self.deactivate_spline_tangent(index, station, selection[1], periodic=True))
                curvatures = authored.get(PERIODIC_FIT_CURVATURES)
                has_curvature = curvatures is not None and curvatures[station] is not None
                menu.addAction('Set Fit-Point Curvature…',
                               lambda: self.edit_fit_curvature(index, station, selection[1], periodic=True))
                menu.addAction('Edit Curvature Handle' if has_curvature else 'Activate Curvature Handle',
                               lambda: self.edit_fit_curvature(index, station, selection[1], drag=True, periodic=True))
                if has_curvature:
                    menu.addAction('Remove Curvature Target…',
                                   lambda: self.edit_fit_curvature(index, station, selection[1], remove=True, periodic=True))
            fixed = any(c.get('kind') == 'fixed' and c.get('entities') == [selection[1]]
                        for c in feature.parameters.get('constraints', []))
            menu.addAction('Unfix point' if fixed else 'Fix point', lambda: self.edit_sketch_selection('unfix' if fixed else 'fix'))
            menu.addAction('Set point coordinates', lambda: self.edit_sketch_selection('coordinates'))
        elif selection[0] == 'entity':
            from UI.model.sketch_fit_geometry import has_edited_fit_geometry
            menu.addAction('Toggle construction geometry', lambda: self.edit_sketch_selection('construction'))
            feature = next(item for item in manager.history_edit_graph.features if item.id == manager.history_edit_id)
            entity = feature.parameters['entities'][selection[1]]
            if entity.get('type') == 'line' and len(entity.get('points', [])) == 2:
                menu.addAction('Horizontal', lambda: self.edit_sketch_selection('horizontal'))
                menu.addAction('Vertical', lambda: self.edit_sketch_selection('vertical'))
                menu.addAction('Length dimension', lambda: self.edit_sketch_selection('length'))
                menu.addAction('Line Direction Dimension', lambda: self.edit_sketch_selection('line_angle'))
            if entity.get('type') in ('circle', 'arc'):
                menu.addAction('Radius dimension', lambda: self.edit_sketch_selection('radius'))
                menu.addAction('Diameter dimension', lambda: self.edit_sketch_selection('diameter'))
            if entity.get('type') == 'arc':
                menu.addAction('Arc Sweep Dimension', lambda: self.edit_sketch_selection('arc_sweep'))
            if entity.get('type') in ('line_blend', 'curve_blend'):
                index = selection[1]
                target_mode = 'G2' if entity.get('continuity', 'G1') == 'G1' else 'G1'
                menu.addAction('Switch to Curvature Blend (G2)…' if target_mode == 'G2' else 'Switch to Tangent Blend (G1)…',
                               lambda: self.change_sketch_blend_continuity(index, target_mode))
                menu.addAction('Inspect Blend Continuity', lambda: self.inspect_sketch_blend(index))
                menu.addAction('Copy Blend as Independent Curve', lambda: self.copy_sketch_geometry(independent_blend=True))
            if entity.get('type') in ('nurbs', 'periodic_nurbs'):
                if entity.get('conic'):
                    index = selection[1]
                    menu.addAction('Edit Conic Rho', lambda: self.edit_sketch_conic_rho(index))
                    if not isinstance(entity['weights'][1], str):
                        menu.addAction('Drag Rho Handle', lambda: self.edit_sketch_conic_rho(index, drag=True))
                else:
                    menu.addAction('NURBS weights and knots', lambda: self.edit_sketch_selection('nurbs'))
                    if entity.get('type') == 'nurbs':
                        index = selection[1]
                        menu.addAction('Insert Spline Control Point', lambda: self.refine_sketch_control_spline(index))
                        if entity.get('degree') in (2, 3, 4):
                            menu.addAction('Increase Spline Degree…',
                                           lambda: self.refine_sketch_control_spline(index, degree=5))
                        if entity.get('degree') in (4, 5):
                            menu.addAction('Reduce Spline Degree…', lambda: self.reduce_sketch_control_spline(index))
            palette = getattr(self, 'sketch_palette', None)
            if palette is not None:
                comb = palette.curvature_comb
                if comb.selection(comb.source()[1]) == selection[1]:
                    menu.addAction('Toggle Curvature Display', comb.toggle_for_selection)
            if entity.get('type') == 'fit_spline':
                index = selection[1]
                def insert_fit_point():
                    try:
                        manager.start_sketch_fit_insert(index)
                    except (ValueError, RuntimeError) as exc:
                        self.report_status(str(exc))
                menu.addAction('Insert Spline Fit Point', insert_fit_point)
                menu.addAction('Open Fit Spline…' if entity.get('fit_closed') else 'Close Fit Spline…',
                               lambda: self.toggle_spline_closed(index))
            if entity.get('type') in ('spline', 'fit_spline', 'nurbs') and not has_edited_fit_geometry(entity):
                menu.addAction('Tangent to curve', lambda: self.edit_sketch_selection('spline_tangent'))
                menu.addAction('Curvature to curve', lambda: self.edit_sketch_selection('spline_curvature'))
            from UI.model.sketch_slot_centerline import SLOT_KINDS
            if entity.get('type') in SLOT_KINDS:
                graph,sketch_id,index=manager.history_edit_graph,manager.history_edit_id,selection[1]
                def select_centerline():
                    try:
                        manager.select_slot_centerline(index,expected_graph=graph,expected_sketch=sketch_id)
                    except (ValueError,RuntimeError) as exc:
                        self.report_status(str(exc))
                tr=getattr(getattr(self,'shell_language',None),'text',lambda value:value)
                menu.addAction(tr('Select Slot Centerline'),select_centerline)
            if entity.get('type') in ('ellipse', 'slot', 'polyline_slot', 'arc_slot', 'spline_slot', 'composite_path_slot'):
                menu.addAction('Edit geometry parameters', lambda: self.edit_sketch_selection('geometry'))
            if entity.get('type') == 'text':
                menu.addAction('Edit Text', lambda: self.edit_sketch_text(index=selection[1]))
                menu.addAction('Explode Text…', lambda: self.explode_selected_sketch_text(selection[1]))
            if (entity.get('type') in ('line', 'arc', 'circle', 'ellipse', 'spline', 'fit_spline', 'nurbs', 'periodic_nurbs')
                    and not has_edited_fit_geometry(entity)):
                menu.addAction('Curvature between curves', lambda: self.edit_sketch_selection('curve_curvature'))
            menu.addAction('Add constraint…', lambda: self.edit_sketch_selection('constraint'))
            menu.addAction('Delete element', lambda: self.edit_sketch_selection('delete'))

    def edit_sketch_selection(self, action):
        manager = self.action_manager
        selection = manager.history_selection
        try:
            if action == 'fix' and selection[0] == 'point':
                from UI.model.sketch_drag import add_sketch_constraint
                point = manager.history_edit_graph.results[manager.history_edit_id].constraint_status.points[selection[1]]
                manager.history_edit_graph = add_sketch_constraint(manager.history_edit_graph, manager.history_edit_id,
                    {'kind': 'fixed', 'entities': [selection[1]], 'value': list(map(float, point))})
            elif action == 'unfix' and selection[0] == 'point':
                from UI.model.sketch_drag import remove_sketch_constraint
                feature = next(item for item in manager.history_edit_graph.features if item.id == manager.history_edit_id)
                index = next(i for i, entry in enumerate(feature.parameters.get('constraints', []))
                             if entry.get('kind') == 'fixed' and entry.get('entities') == [selection[1]])
                manager.history_edit_graph = remove_sketch_constraint(manager.history_edit_graph, manager.history_edit_id, index)
            elif action == 'coordinates' and selection[0] == 'point':
                point = manager.history_edit_graph.results[manager.history_edit_id].constraint_status.points[selection[1]]
                x, ok = self.panel_inputs.getDouble(self.window, 'Point', 'X:', float(point[0]), -1000000, 1000000, 4)
                if not ok: return
                y, ok = self.panel_inputs.getDouble(self.window, 'Point', 'Y:', float(point[1]), -1000000, 1000000, 4)
                if not ok: return
                manager.move_history_point(selection[1], (x, y))
                return
            elif action in ('horizontal', 'vertical') and selection[0] == 'entity':
                from UI.model.sketch_drag import add_sketch_constraint
                feature = next(item for item in manager.history_edit_graph.features if item.id == manager.history_edit_id)
                entity = feature.parameters['entities'][selection[1]]
                if entity.get('type') != 'line' or len(entity.get('points', [])) != 2:
                    raise ValueError('Select a single line segment.')
                manager.history_edit_graph = add_sketch_constraint(manager.history_edit_graph, manager.history_edit_id,
                    {'kind': action, 'entities': [entity['points']]})
            elif action in ('length', 'radius', 'diameter', 'line_angle', 'arc_sweep') and selection[0] == 'entity':
                self.dimension_selected_sketch_entity('distance' if action == 'length' else action, selection[1])
                return
            elif action == 'conic_rho' and selection[0] == 'entity':
                self.edit_sketch_conic_rho(selection[1])
                return
            elif action == 'nurbs' and selection[0] == 'entity':
                from UI.main.scene_sketch_commands import SceneSketchCommands
                SceneSketchCommands(manager, self.window, self.panel_inputs).edit_nurbs_parameters(selection[1])
                return
            elif action in ('spline_tangent', 'spline_curvature') and selection[0] == 'entity':
                from UI.main.scene_sketch_commands import SceneSketchCommands
                mode = 'tangent_spline' if action == 'spline_tangent' else 'curvature_spline'
                SceneSketchCommands(manager, self.window, self.panel_inputs).create_spline_constraint(mode, selection[1])
                return
            elif action == 'curve_curvature' and selection[0] == 'entity':
                from UI.main.scene_sketch_commands import SceneSketchCommands
                SceneSketchCommands(manager, self.window, self.panel_inputs).create_curve_curvature(selection[1])
                return
            elif action == 'geometry' and selection[0] == 'entity':
                graph = FeatureGraph.from_data(manager.history_edit_graph.to_data())
                feature = next(item for item in graph.features if item.id == manager.history_edit_id)
                params = feature.parameters
                entity = params['entities'][selection[1]]
                kind = entity['type']
                if kind == 'slot':
                    names = entity['points']
                    state = graph.results[feature.id].constraint_status
                    start, end, width = (np.asarray(state.points[name], dtype=float) for name in names)
                    axis = end - start
                    axis /= np.linalg.norm(axis)
                    normal = np.array([-axis[1], axis[0]])
                    signed_radius = float(np.dot(width - start, normal))
                    value, ok = self.panel_inputs.getDouble(self.window, 'Slot', 'Width:', abs(signed_radius) * 2, .00001, 1000000, 4)
                    if not ok: return
                    manager.move_history_point(names[2], start + normal * np.copysign(value / 2, signed_radius))
                    return
                fields = [('radius_x', 'Major radius'), ('radius_y', 'Minor radius'), ('rotation', 'Rotation (degrees)')] if kind == 'ellipse' else [('radius', 'Half-width')]
                if kind == 'ellipse':
                    from UI.model.parametric_sketch import ELLIPSE_AXES, ellipse_radius_name
                    driven_axes = {constraint['entities'][0][1] for constraint in params.get('constraints', ())
                                   if constraint['kind'] == 'ellipse_axis_radius' and not constraint.get('driven')}
                    locked = {f'radius_{axis}' for axis in ELLIPSE_AXES
                              if ellipse_radius_name(selection[1], axis) in driven_axes}
                    fields = [(key, label) for key, label in fields if key not in locked]
                    if locked:
                        self.report_status('Edit constrained ellipse sizes from their dimension labels.')
                    if not entity.get('is_closed', True):
                        fields += [('start_angle', 'Start angle'), ('end_angle', 'End angle')]
                for key, label in fields:
                    value, ok = self.panel_inputs.getText(self.window, 'Geometry', label + ':', text=str(entity.get(key, 0)))
                    if not ok: return
                    entity[key] = value
                graph.edit(feature.id, parameters=params)
                manager.history_edit_graph = graph
            elif action == 'constraint' and selection[0] == 'entity':
                from UI.main.scene_sketch_commands import SceneSketchCommands
                SceneSketchCommands(manager, self.window, self.panel_inputs).create_constraint()
                return
            elif action == 'delete' and selection[0] == 'entity':
                from UI.model.sketch_delete_curve import native_delete_supported
                graph = FeatureGraph.from_data(manager.history_edit_graph.to_data(), previous=manager.history_edit_graph)
                feature = next(item for item in graph.features if item.id == manager.history_edit_id)
                params, index = feature.parameters, selection[1]
                if native_delete_supported(params['entities'][index]):
                    return self.delete_history_sketch_curve(index)
                # Keep the existing edit rules for kinds outside this bounded command.
                if params.get('constraints'):
                    raise ValueError('Remove sketch constraints before deleting an element.')
                if any(e.get('type') in ('spline_slot', 'composite_path_slot') for e in params['entities']):
                    raise ValueError('Remove dependent curve slots before deleting an element.')
                params['entities'].pop(index)
                graph.edit(feature.id, parameters=params)
                manager.history_edit_graph = graph
                manager.history_selection = None
            elif action == 'construction' and selection[0] == 'entity':
                graph = FeatureGraph.from_data(manager.history_edit_graph.to_data())
                feature = next(item for item in graph.features if item.id == manager.history_edit_id)
                params = feature.parameters
                entity = params['entities'][selection[1]]
                entity['construction'] = not entity.get('construction', False)
                graph.edit(feature.id, parameters=params)
                manager.history_edit_graph = graph
            manager.render_history_sketch()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self.window, 'Sketch', str(exc))
        
    def add_style(self):
        from UI.main.theme import DARK, LIGHT, apply_theme
        system_dark = QtGui.QGuiApplication.styleHints().colorScheme() == QtCore.Qt.ColorScheme.Dark
        dark = self.theme_mode in ('dark', 'contrast') or self.theme_mode == 'system' and system_dark
        apply_theme(self.window, dark, self.theme_mode == 'contrast')
        self.refresh_history_icons()
        self.navigation.reposition()
        colors = DARK if dark else LIGHT
        if (lights := getattr(self, 'theme_lights', None)) is not None:
            lights.SetKeyLightIntensity(1.0 if dark else 1.48)
        if (controls := getattr(self, 'view_controls', None)) is not None:
            controls.set_theme_background(colors['canvas'], colors['canvas_top'])
        else:
            self.plotter.set_background(colors['canvas'], top=colors['canvas_top'])
        self.navigation_cube.reposition()
        self.browser_panel.reposition()

    def set_theme(self, mode):
        self.theme_mode = mode
        if hasattr(self, 'preferences'):
            self.preferences['theme'] = mode
        self.settings.setValue('appearance/theme', mode)
        self.add_style()
        self.refresh_timeline()

    def system_theme_changed(self, _scheme):
        if self.theme_mode == 'system':
            self.add_style()
            self.refresh_timeline()

    def ribbon_group(self, layout, key, label, commands, visible, *, families=(), moved_pins=(), wide=(),
                     trailing_separator=True):
        sketch = bool(layout.parentWidget().property('sketchRibbon'))
        workspace = 'sketch' if sketch else (layout.parentWidget().property('designRibbonKey') or 'solid')
        if layout.parentWidget().property('designRibbonKey') == 'solid':
            self._solid_ribbon_commands.update((command[0], command) for command in commands)
        group = RibbonGroup(label, getattr(self, 'settings', None), f'toolbar/{workspace}/{key}',
                            constraint_panel=sketch and key == 'constraints')
        group.find_shortcut_binding = self.ribbon_shortcut_binding
        group.open_shortcut_settings = self.open_ribbon_shortcut_settings
        group.setProperty('ribbonSecondary', workspace == 'solid' and key in ('configure', 'insert', 'assemble'))
        self.add_menu_commands(group.menu, commands, sketch=sketch, ribbon=True)
        for action in group.menu.actions():
            action.setProperty('designWorkspace', workspace)
            action.setProperty('designRibbonGroup', key)
        if not sketch and key in ('create', 'modify', 'construct', 'assemble'):
            from UI.model.component_graph import COMPONENT_SCOPED_SOLID_TOOLS
            local={'sketch','box','cylinder','sphere','cone','torus','extrude','revolve'}
            if workspace=='solid':
                local.update(COMPONENT_SCOPED_SOLID_TOOLS)
            for action in group.menu.actions():
                if action.property('toolKey') not in local:
                    action.setProperty('requiresRootContext',True)
        if group.constraint_panel:
            for action in group.menu.actions():
                key = action.property('toolKey').removeprefix('constraint_')
                if key in CONSTRAINT_RIBBON_HELP:
                    action.setToolTip(CONSTRAINT_RIBBON_HELP[key])
                else:
                    action.setProperty('advancedConstraint', True)
        group.populate(visible, families=families, moved_pins=moved_pins, wide=wide)
        layout.addWidget(group)
        if trailing_separator:
            separator = QtWidgets.QFrame()
            separator.setFixedWidth(1)
            separator.setProperty('role', 'ribbonSeparator')
            layout.addWidget(separator)
        return group

    def add_menu_commands(self, menu, commands, *, sketch=False, ribbon=False):
        for key, title, callback in commands:
            action = menu.addAction(tool_icon(key), title)
            action.setProperty('commandId', key)
            if ribbon:
                action.setProperty('toolKey', key)
                action.setProperty('sketchRibbonCommand', sketch)
                action.triggered.connect(lambda _checked=False, a=action, run=callback:
                                         self.run_ribbon_command(a, run, sketch))
            else:
                action.triggered.connect(callback)
            self.command_actions.setdefault(key, action)
            if sketch:
                if key in SKETCH_SHORTCUTS:
                    if default := SKETCH_SHORTCUTS[key]:
                        action.setProperty('shortcutLabel', default)
                    self.sketch_actions[key] = action

    def ribbon_layout(self):
        ribbon = QtWidgets.QFrame()
        ribbon.setObjectName("ribbon")
        layout = QtWidgets.QHBoxLayout(ribbon)
        layout.setContentsMargins(7, 2, 7, 2)
        layout.setSpacing(2)
        return ribbon, layout

    def pick_extrusion_browser_sketch(self, item, _column):
        dialog = getattr(self, 'active_operation_dialog', None)
        if type(dialog) is ExtrudeDialog:
            key = item.data(0, self.model_browser.OBJECT_ROLE)
            if key and key[0] == 'sketch':
                modifiers = QtWidgets.QApplication.keyboardModifiers()
                dialog.choose_sketch(key[1], additive=bool(modifiers & (
                    QtCore.Qt.KeyboardModifier.ShiftModifier | QtCore.Qt.KeyboardModifier.ControlModifier)))

    def pick_extrusion_timeline_sketch(self, item):
        dialog = getattr(self, 'active_operation_dialog', None)
        if type(dialog) is ExtrudeDialog and (identity := item.data(QtCore.Qt.UserRole)):
            modifiers = QtWidgets.QApplication.keyboardModifiers()
            dialog.choose_sketch(identity, additive=bool(modifiers & (
                QtCore.Qt.KeyboardModifier.ShiftModifier | QtCore.Qt.KeyboardModifier.ControlModifier)))

    def open_measure(self):
        manager = self.action_manager
        if not self._direct_model_allowed() or (manager.current_part is None and not visible_profile_actors(manager)):
            self.report_status('Finish the active operation and show a solid or a sketch profile before using Measure.')
            return False
        language = getattr(getattr(self, 'shell_language', None), 'text', None)
        length_precision, angle_precision = getattr(manager, 'dimension_precision', (3, 3))
        display = {'precision': self.settings.value('measure/precision', length_precision, type=int),
                   'angle_precision': self.settings.value('measure/angle_precision', angle_precision, type=int),
                   'secondary_unit': self.settings.value('measure/secondary_unit', '', type=str),
                   'xyz_delta': self.settings.value('measure/xyz_delta', True, type=bool),
                   'show_snaps': self.settings.value('measure/show_snaps', False, type=bool)}
        if getattr(manager, 'viewport_navigation_mode', None):
            self.set_navigation_mode(None)
        mass = getattr(self, 'mass_analysis', None)
        dialog = MeasureDialog(manager, self.window, display=display, translate=language,
                               point_picker=mass.pick if mass is not None else None)
        overlay = MeasureOverlay(manager.plotter, geometry_for=dialog.selection.display_geometry)
        manager.clear_scene_hover(render=False)
        manager.operation_scene_hover = dialog.scene_hover
        dialog.canvas = self.plotter
        self.plotter.installEventFilter(dialog)

        def refresh_overlay(*_):
            overlay.refresh(dialog.targets, dialog.measurement, xyz_delta=dialog.delta.isChecked(),
                            label_text=dialog.canvas_value())

        def finish(*_):
            manager.operation_scene_hover = None
            self.plotter.removeEventFilter(dialog)
            overlay.clear()
            for key, value in dialog.display_options().items():
                self.settings.setValue(f'measure/{key}', value if value is not None else '')

        dialog.display_changed.connect(refresh_overlay)
        dialog.hover_measurement.connect(lambda key: overlay.emphasize(key, angle_text=dialog.canvas_angle()))
        dialog.hover_target.connect(overlay.hover)
        dialog.snap_candidates.connect(overlay.show_snap_points)
        dialog.finished.connect(finish)
        self.show_scene_operation(dialog, 'Measure')
        refresh_overlay()
        self.plotter.setFocus()
        return True

    def review_appearance_removal(self, keys):
        from UI.model.body_override_review import review_body_overrides
        from UI.model.component_appearance import visible_component_appearance
        from UI.model.face_override_review import review_face_overrides

        manager, browser = self.action_manager, self.model_browser
        part, graph = manager.current_part, manager.parametric_graph
        active = manager.active_component_occurrence
        document = getattr(getattr(self, 'documents', None), 'current', None)
        keys = tuple(sorted(set(keys)))
        if part is None or not keys or len({kind for kind, _ in keys}) != 1:
            return None
        kind = keys[0][0]
        indices = tuple(index for _, index in keys)

        def snapshot():
            hidden = browser.hidden_bodies
            if kind == 'face':
                rows = browser.face_appearance_snapshot()
                return (review_face_overrides(browser.face_appearance_index(), rows, indices, hidden), ()) if rows else ((), ())
            rows = browser.body_appearance_snapshot()
            if not rows:
                return (), ()
            groups = []
            if kind == 'component':
                for occurrence in indices:
                    target = visible_component_appearance(graph, occurrence, hidden)
                    if target is None or active not in (None, occurrence):
                        return (), ()
                    groups.append((occurrence, target))
                targets = {index for _, target in groups for index in target.indices}
            elif kind == 'body':
                targets = indices
                if active is not None:
                    owners = manager.project_selection.component_index()[0]
                    if any(owners.get(index) != active for index in indices):
                        return (), ()
            else:
                return (), ()
            review = review_body_overrides(part.solids(), browser._current_body_ids(), rows, targets, hidden)
            return review, tuple(groups)

        try:
            review, groups = snapshot()
        except ValueError:
            return None
        if not review:
            return None

        def invoke():
            if (self.action_manager is not manager or self.model_browser is not browser
                    or manager.current_part is not part or manager.parametric_graph is not graph
                    or manager.active_component_occurrence != active
                    or getattr(getattr(self, 'documents', None), 'current', None) is not document):
                return False
            try:
                if snapshot() != (review, groups):
                    return False
            except ValueError:
                return False
            if kind == 'face':
                return self.open_appearance(keys, remove_face_review=review)
            return self.open_appearance(keys, remove_body_review=(review, groups))

        return invoke

    def review_texture_map_controls(self, faces):
        from UI.model.texture_map_review import review_texture_map

        manager, browser = self.action_manager, self.model_browser
        part, graph, active = manager.current_part, manager.parametric_graph, manager.active_component_occurrence
        document = getattr(getattr(self, 'documents', None), 'current', None)
        faces = tuple(faces)
        if part is None or len(faces) != 1:
            return None

        def snapshot():
            rows = browser.face_appearance_snapshot()
            return review_texture_map(browser.face_appearance_index(), rows, faces, browser.hidden_bodies) if rows else None

        review = snapshot()
        if review is None:
            return None

        def invoke():
            if (self.action_manager is not manager or self.model_browser is not browser
                    or manager.current_part is not part or manager.parametric_graph is not graph
                    or manager.active_component_occurrence != active
                    or getattr(getattr(self, 'documents', None), 'current', None) is not document
                    or snapshot() != review):
                return False
            return self.open_appearance({('face', review.face)}, texture_map_review=review)

        return invoke

    def open_appearance(self, keys=None, *, remove_face_review=None, remove_body_review=None, texture_map_review=None):
        manager = self.action_manager
        if manager.interaction_locked or manager.profile_selection_callback is not None:
            return False
        if manager.sketch_editing or manager.pending_sketch or manager.selecting_sketch_plane:
            self.report_status('Finish the active sketch before opening Appearance.')
            return False
        if manager.current_part is None or not manager.current_part.solids():
            self.report_status('Create a solid body before opening Appearance.')
            return False
        if getattr(manager, 'viewport_navigation_mode', None):
            self.set_navigation_mode(None)
        if keys is None:
            keys = manager.project_selection.keys()
        bodies = [index for kind, index in keys if kind == 'body']
        faces = [index for kind, index in keys if kind == 'face']
        components = [identity for kind, identity in keys if kind == 'component'] if not (bodies or faces) else []
        dialog = AppearanceDialog(self, bodies, initial_faces=faces, initial_components=components)
        dialog.finished.connect(dialog.finish_preview)
        self.show_scene_operation(dialog, 'Appearance')
        dialog.activate()
        if ((remove_face_review is not None and not dialog.preview_remove_face_overrides(remove_face_review))
                or (remove_body_review is not None and not dialog.preview_remove_body_overrides(*remove_body_review))
                or (texture_map_review is not None and not dialog.open_texture_map_controls(texture_map_review))):
            dialog.reject()
            return False
        self.plotter.setFocus()
        return True

    def selected_body_targets(self, keys=None):
        manager = self.action_manager
        if keys is None:
            keys = manager.project_selection.keys()
            fallback = manager.selected_body_index()
        else:
            fallback = None
        bodies = {index for kind, index in keys if kind == 'body'}
        if not bodies and fallback is not None:
            return {fallback}
        return bodies

    def _material_target_name(self, occurrence):
        if occurrence is None:
            return None
        browser = getattr(self, 'model_browser', None)
        row = browser.object_rows.get(('component', occurrence)) if browser is not None else None
        return row.text(0) if row is not None else None

    def open_physical_material(self, keys=None, *, occurrence=None, preset=None, visible_component_only=False):
        from copy import deepcopy

        from UI.main.panel_inputs import run_viewport_tool
        from UI.model.component_material import component_material_target
        from UI.model.legacy_material import prepare_legacy_material
        from UI.model.material_body_identity import prepare_reviewed_material_targets

        manager = self.action_manager
        translate = getattr(getattr(self, 'shell_language', None), 'text', str)
        if not self._direct_model_allowed():
            return False
        graph, part = manager.parametric_graph, manager.current_part
        documents = getattr(self, 'documents', None)
        document = getattr(documents, 'current', None)
        active = manager.active_component_occurrence
        if part is None:
            self.report_status(translate('Select at least one solid body.'))
            return False
        if graph is not None and graph.latest_solid is not part:
            self.report_status(translate('Finish the active edit before assigning a material.'))
            return False
        try:
            if active is not None:
                raise ValueError('Activate Root to assign a physical material.')
            if occurrence is None:
                targets = tuple(sorted(self.selected_body_targets(keys)))
            else:
                targets = component_material_target(graph, occurrence).indices
            browser = getattr(self, 'model_browser', None)

            def visible_scope_is_current():
                return (not visible_component_only or occurrence is not None
                        and browser is not None and self.model_browser is browser
                        and not set(targets).intersection(browser.hidden_bodies))

            if not visible_scope_is_current():
                raise ValueError('Component mode requires all bodies owned by the component to be visible.')
            legacy = graph is None
            new_ids = 0
            if legacy:
                undo, redo = tuple(manager.undo_stack), tuple(manager.redo_stack)
                timeline = deepcopy({'entries': manager.timeline.entries, 'cursor': manager.timeline.cursor})
                material_graph, mapped = prepare_legacy_material(part, undo, redo, timeline, targets)
            else:
                revision = graph.to_data()
                if occurrence is None:
                    review = prepare_reviewed_material_targets(graph, targets, step_name=translate('Review material bodies'))
                    material_graph, mapped, new_ids = review.graph, review.indices, review.new_id_count
                else:
                    material_graph, mapped = graph, targets
            # Never silently assign to unnamed or shared ambiguous solids.
            material_graph.edit_body_material(mapped, None)
            assigned = [material_graph.body_material(index) for index in mapped]
            current = assigned[0] if all(material == assigned[0] for material in assigned) else None
            dialog = PhysicalMaterialDialog(len(mapped), current, self.window, translate=translate,
                                            settings=getattr(self, 'settings', None),
                                            run_tool=lambda child: run_viewport_tool(self, child),
                                            legacy_base=legacy, preset=preset, reviewed_id_count=new_ids,
                                            component_name=self._material_target_name(occurrence))
            try:
                if run_viewport_tool(self, dialog) != QtWidgets.QDialog.Accepted:
                    return False
                if (self.action_manager is not manager or manager.current_part is not part
                        or manager.parametric_graph is not graph or manager.active_component_occurrence != active
                        or getattr(self, 'documents', None) is not documents
                        or getattr(documents, 'current', None) is not document or not self._direct_model_allowed()):
                    raise ValueError('The model changed while assigning a material.')
                if not visible_scope_is_current():
                    raise ValueError('Component mode requires all bodies owned by the component to be visible.')
                if legacy:
                    if (tuple(map(id, manager.undo_stack)) != tuple(map(id, undo))
                            or tuple(map(id, manager.redo_stack)) != tuple(map(id, redo))
                            or manager.timeline.entries != timeline['entries'] or manager.timeline.cursor != timeline['cursor']):
                        raise ValueError('The model changed while assigning a material.')
                    if dialog.material is None:
                        return False
                elif graph.to_data() != revision:
                    raise ValueError('The model changed while assigning a material.')
                if new_ids and dialog.material is None:
                    return False
                updated = material_graph.edit_body_material(mapped, dialog.material)
            finally:
                dialog.deleteLater()
            if not updated.is_material_only_edit_of(material_graph):
                return False

            if manager.install_parametric_graph(updated, preserve_camera=True) is False:
                return False
            self.report_status(translate('Physical material updated. Appearance overrides were preserved.'))
            return True
        except (ValueError, RuntimeError) as exc:
            self.report_status(translate(str(exc)))
            return False

    def manage_materials(self):
        from UI.main.material_component_drop import MaterialBrowserDrop, MaterialViewportTarget
        from UI.main.material_library_dialog import MaterialLibraryDialog
        from UI.main.panel_inputs import PanelInputs, run_viewport_tool
        from UI.model.component_material import component_material_target
        from UI.model.material_body_identity import review_material_indices

        translate = getattr(getattr(self, 'shell_language', None), 'text', str)
        dialog = MaterialLibraryDialog(self.settings, self.window, translate=translate,
                                       run_tool=lambda child: run_viewport_tool(self, child))
        bridge = getattr(self, 'panel_inputs', None)
        browser = getattr(self, 'model_browser', None)
        manager = getattr(self, 'action_manager', None)
        graph = getattr(manager, 'parametric_graph', None)
        part = getattr(manager, 'current_part', None)
        revision = graph.to_data() if graph is not None else None
        document = getattr(getattr(self, 'documents', None), 'current', None)
        active = getattr(manager, 'active_component_occurrence', None)
        readiness = {}

        def can_target(key):
            if (self.model_browser is not browser or self.action_manager is not manager
                    or manager.parametric_graph is not graph or part is None or manager.current_part is not part
                    or manager.active_component_occurrence != active
                    or getattr(getattr(self, 'documents', None), 'current', None) is not document
                    or key not in browser.object_rows):
                return False
            kind, identity = key
            if kind == 'body':
                if type(identity) is not int or not 0 <= identity < len(part.solids()):
                    return False
                if graph is None:
                    # Opening Physical Material reviews a frozen copy and
                    # verifies the identity before applying to this snapshot.
                    return active is None
            if graph is None or graph.latest_solid is not part or graph.to_data() != revision:
                return False
            if key not in readiness:
                try:
                    if kind=='body' and graph.body_names[graph.latest_solid_id][identity] is None:
                        review_material_indices(part,graph.body_names[graph.latest_solid_id],(identity,))
                    else:
                        mapped = component_material_target(graph, identity).indices if kind == 'component' else (identity,)
                        graph.edit_body_material(mapped, None)
                except (KeyError,IndexError,ValueError,RuntimeError):
                    readiness[key] = False
                else:
                    readiness[key] = True
            return readiness[key]

        binding = None
        if (active is None and part is not None and browser is not None and isinstance(bridge, PanelInputs)
                and self._direct_model_allowed()
                and any(key[0] in ('body', 'component') and can_target(key) for key in browser.object_rows)):
            scene_target = None
            if getattr(self, 'scene_selection', None) is not None and getattr(manager, 'plotter', None) is not None:
                if any(key[0] == 'component' and can_target(key) for key in browser.object_rows):
                    dialog.enable_component_viewport_drop()
                scene_target = MaterialViewportTarget(self, manager, browser)
            binding = MaterialBrowserDrop(browser, dialog, can_target, scene_target=scene_target)
            tooltip = ('Drag a material onto a visible solid, or onto a body or component in the Browser.'
                       if scene_target is not None else
                       'Drag a material onto a body or component in the Browser to review the assignment.')
            dialog.table.setToolTip(translate(tooltip))
        try:
            accepted = run_viewport_tool(self, dialog) == QtWidgets.QDialog.Accepted
            dropped = dialog.material_drop
        finally:
            if binding is not None:
                binding.detach()
            dialog.deleteLater()
        if binding is not None and dropped is not None and self._direct_model_allowed() and can_target(dropped[0]):
            key, preset = dropped
            if binding.drop_from_viewport and not scene_target.review_indices(key):
                return False
            if key[0] == 'component':
                return self.open_physical_material(occurrence=key[1], preset=preset,
                                                   visible_component_only=binding.drop_from_viewport)
            return self.open_physical_material({key}, preset=preset)
        return accepted

    def show_body_properties(self, index=None):
        manager = self.action_manager
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        if not self._direct_model_allowed() or manager.current_part is None:
            return False
        if index is None:
            targets = self.selected_body_targets()
            if len(targets) != 1:
                self.report_status(translate('Select exactly one body.'))
                return False
            index = next(iter(targets))
        solids = list(manager.current_part.solids())
        if not 0 <= index < len(solids):
            return False
        try:
            data = measure_model(solids[index])
        except ValueError as exc:
            self.report_status(translate(str(exc)))
            return False
        graph = manager.parametric_graph
        material = graph.body_material(index) if graph is not None and graph.latest_solid is manager.current_part else None
        unit = manager.document_units
        scale = LENGTH_UNITS[unit]
        dimensions = ' × '.join(f'{value / scale:.4f}' for value in data['dimensions'])
        fields = [f"{translate('Volume')}: {data['volume'] / scale**3:.4f} {unit}³",
                  f"{translate('Surface Area')}: {data['area'] / scale**2:.4f} {unit}²",
                  f"{translate('Bounds')}: {dimensions} {unit}"]
        if material is None:
            fields.append(translate('Mass is unavailable until a physical material is assigned.'))
        else:
            density = material['density_kg_m3']
            mass = data['volume'] * density * 1e-9  # mm³ × kg/m³
            fields.extend((f"{translate('Physical Material')}: {material['name']}",
                           f"{translate('Density')}: {density:.6g} kg/m³",
                           f"{translate('Mass')}: {mass:.6g} kg"))
        return self._show_properties(translate('Body Properties'), fields)

    def open_component_pattern(self, *, circular=False, along_path=False):
        from UI.main.component_pattern_dialog import open_component_pattern

        return open_component_pattern(self, circular=circular, along_path=along_path)

    def open_spatial_component_pattern(self, *, occurrence=None, edit_id=None):
        from UI.main.spatial_component_pattern_dialog import open_spatial_component_pattern

        return open_spatial_component_pattern(self, occurrence=occurrence, edit_id=edit_id)

    def edit_component_pattern_or_position(self, feature):
        from UI.main.component_pattern_dialog import edit_component_pattern_axis, edit_component_pattern_path
        from UI.main.linked_component_commands import edit_linked_position
        from UI.model.component_axis_pattern import COMPONENT_AXIS_PATTERN
        from UI.model.component_path_pattern import COMPONENT_PATH
        from UI.model.component_spatial_pattern import SPATIAL_PATTERN

        if SPATIAL_PATTERN in feature.parameters:
            return self.open_spatial_component_pattern(edit_id=feature.id)
        if COMPONENT_AXIS_PATTERN in feature.parameters:
            return edit_component_pattern_axis(self, feature.id)
        if COMPONENT_PATH in feature.parameters:
            return edit_component_pattern_path(self, feature.id)
        return edit_linked_position(self, feature.parameters['occurrence'])

    def open_mirror_component(self, occurrence=None, *, edit_id=None):
        from UI.main.component_mirror_dialog import open_component_mirror

        return open_component_mirror(self, occurrence, edit_id=edit_id)

    def show_component_properties(self, occurrence_id):
        from UI.main.component_properties import open_component_properties

        return open_component_properties(self, occurrence_id)

    def _show_properties(self, title, fields):
        from UI.main.panel_inputs import run_viewport_tool

        if isinstance(getattr(self, 'panel_inputs', None), PanelInputs):
            dialog = QtWidgets.QDialog(self.window)
            dialog.setObjectName('bodyPropertiesPanel')
            dialog.setWindowTitle(title)
            layout = QtWidgets.QVBoxLayout(dialog)
            label = QtWidgets.QLabel('\n'.join(fields), dialog)
            label.setTextFormat(QtCore.Qt.PlainText)
            label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse | QtCore.Qt.TextSelectableByKeyboard)
            label.setWordWrap(True)
            layout.addWidget(label)
            buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close, dialog)
            buttons.rejected.connect(dialog.reject)
            layout.addWidget(buttons)
            try:
                run_viewport_tool(self, dialog)
            finally:
                dialog.deleteLater()
            return True
        popup = QtWidgets.QMessageBox(self.window)
        popup.setWindowTitle(title)
        popup.setTextFormat(QtCore.Qt.PlainText)
        popup.setText('\n'.join(fields))
        popup.setStandardButtons(QtWidgets.QMessageBox.Ok)
        try:
            popup.exec()
        finally:
            popup.deleteLater()
        return True

    def try_edit_press_pull_round(self, index, *, additional=()):
        from UI.model.fillet_face_edit import editable_fillet_face, grouped_fillet_face

        manager = self.action_manager
        graph, shape = manager.parametric_graph, manager.current_part
        selected = (index, *additional)
        groups = [grouped_fillet_face(graph, shape, face) for face in selected]
        if all(group is not None for group in groups):
            step, selection = groups[0]
            tr = getattr(getattr(self, 'shell_language', None), 'text', str)
            if selection is None or any(other_set is None for _other_step, other_set in groups):
                self.report_status(tr('Edit this fillet in the Timeline; the selected faces do not identify one editable size set.'))
                return True
            if any(other_step.id != step.id or other_set != selection for other_step, other_set in groups):
                self.report_status(tr('Select faces from one fillet set to edit its size with Press Pull.'))
                return True
            from UI.main.press_pull_radius_dialog import PressPullRadiusDialog

            try:
                dialog = PressPullRadiusDialog(self, step, selection, index, additional=additional)
                self.show_scene_operation(dialog, dialog.windowTitle())
            except (ValueError, RuntimeError) as exc:
                self.report_status(tr(str(exc)))
            return True
        if additional:
            return False
        feature = editable_fillet_face(graph, shape, index)
        if feature is None:
            return False
        self.edit_feature_settings(feature)
        return True

    def open_press_pull(self):
        manager = self.action_manager
        if manager.interaction_locked or manager.profile_selection_callback is not None:
            return
        if manager.sketch_editing or manager.pending_sketch or manager.selecting_sketch_plane:
            self.report_status('Finish the active sketch before starting Press Pull.')
            return
        profiles = manager.extrusion_profile_indices()
        if profiles and all(not manager.profiles[index].get('temporary') for index in profiles):
            self.open_extrude_command()
        elif manager.current_part is not None and manager.selected_edge_indices:
            self.show_scene_operation(SolidFeatureDialog(manager, 'fillet_selected', self.window), 'Fillet')
        elif manager.current_part is not None and (manager.selected_face_id >= 0 or manager.selected_face_ids):
            pick = set(manager.selected_face_ids)
            if manager.selected_face_id >= 0:
                pick.add(manager.selected_face_id)
            focal = manager.selected_face_id if manager.selected_face_id in pick else min(pick)
            if not self.try_edit_press_pull_round(focal, additional=tuple(sorted(pick - {focal}))):
                self.show_scene_operation(SolidDetailDialog(manager, 'press_pull', self.window), 'Offset Face')
        else:
            picker = PressPullPicker(manager, self.window)
            picker.picked.connect(self.route_press_pull)
            self.show_scene_operation(picker, 'Press Pull')
            self.plotter.setFocus()

    def route_press_pull(self, kind, index, anchor):
        manager = self.action_manager
        if kind == 'profile':
            # Leave Extrude's existing multi-select workflow in charge after the first pick.
            profile = manager.profiles[index]
            marker = object()
            saved_point = profile.get('pick_point', marker)
            selected = manager.selected_profile_indices[:]
            profile['pick_point'] = anchor
            manager.selected_profile_indices = [index]
            manager._refresh_profile_selection()
            dialog = ExtrudeDialog(manager, (index,), self.window, hidden_body_ids=self.hidden_extrude_body_ids())

            def restore_profile():
                if saved_point is marker:
                    profile.pop('pick_point', None)
                else:
                    profile['pick_point'] = saved_point
                if any(item is profile for item in manager.profiles):
                    manager.selected_profile_indices = selected
                    manager._refresh_profile_selection()
                    manager.plotter.render()

            dialog.rejected.connect(restore_profile)
            self.show_scene_operation(dialog, 'Extrude')
        elif kind == 'edge':
            dialog = SolidFeatureDialog(manager, 'fillet_selected', self.window, edge_indices=(index,))
            self.show_scene_operation(dialog, 'Fillet')
        elif kind == 'face' and not self.try_edit_press_pull_round(index):
            dialog = SolidDetailDialog(manager, 'press_pull', self.window, face_indices=(index,))
            self.show_scene_operation(dialog, 'Offset Face')

    def open_extrude_command(self):
        """Show the command first; the user can then pick its profiles in the canvas."""
        manager = self.action_manager
        if manager.interaction_locked or manager.selecting_sketch_plane:
            return
        if manager.sketch_editing:
            self.disable_active_tool()
            try:
                manager.exit_sketch_mode()
            except Exception as exc:
                if not manager.history_edit_id or not self.offer_reference_repair(exc, finish_sketch=True):
                    QtWidgets.QMessageBox.warning(self.window, 'Sketch', str(exc))
                return
            self.leave_sketch_workspace()
        # Profile selection, handle creation and panel placement can each
        # request a redraw of the same assembly. Draw only the final state.
        display = manager.reusable_display()
        if display is None:
            return self._show_extrusion_panel(manager)
        from UI.main.geometry_jobs import Job, process
        from UI.model.cad_pick_locator import DENSE_CELLS
        from UI.model.display_patch import patch_source
        if display[1].n_cells >= DENSE_CELLS:
            process.prewarm()
            Job(lambda cancel: patch_source(*display), lambda *_: None).start()
        plotter = manager.plotter
        suppressed = plotter.suppress_rendering
        plotter.suppress_rendering = True
        try:
            self._show_extrusion_panel(manager)
        finally:
            plotter.suppress_rendering = suppressed
            if not suppressed:
                plotter.render()

    def _show_extrusion_panel(self, manager):
        indices = manager.extrusion_profile_indices()
        curves = ()
        if manager.parametric_graph is not None and not indices:
            _, curves = manager.selected_sketch_operation_inputs()
        sketches = [identity for kind, identity in manager.project_selection.outlines if kind == 'sketch']
        if (not (indices or curves or sketches) and manager.selected_face_id >= 0
                and not (manager.selected_edge_indices or manager.selected_vertices or manager.project_selection.components)):
            try:
                manager.prepare_selected_face_profile()
                indices = manager.extrusion_profile_indices()
            except ValueError:
                # A body highlight represents multiple faces, not a single
                # extrusion profile. Keep the picker open for a deliberate click.
                pass
        target = manager.selected_extrusion_target() if indices else None
        automatic_profile = None
        if not (indices or curves or sketches) and manager.selected_face_id < 0:
            automatic_profile = manager.sole_visible_extrusion_profile()
            if automatic_profile is not None:
                indices = (automatic_profile,)
        try:
            dialog = ExtrudeDialog(manager, indices, self.window, target=target, curves=curves,
                                   automatic_profile=automatic_profile, hidden_body_ids=self.hidden_extrude_body_ids(),
                                   allow_active_component=True)
        except ValueError as exc:
            self.report_status(str(exc))
            return
        if not (indices or curves):
            for sketch_id in sketches:
                dialog.choose_sketch(sketch_id, additive=True)
        self.show_scene_operation(dialog, 'Extrude')

    def create_solid_tab(self):
        from UI.model.placed_primitive import PRIMITIVE_NAMES

        self._solid_ribbon_commands = {}
        tool_bar, top_layout = self.ribbon_layout()
        tool_bar.setProperty('designRibbonKey', 'solid')
        
        extrude = self.open_extrude_command

        def revolve():
            manager = self.action_manager
            if manager.sketch_editing:
                self.disable_active_tool()
                try:
                    manager.exit_sketch_mode()
                except Exception as exc:
                    QtWidgets.QMessageBox.warning(self.window, 'Sketch', str(exc))
                    return
                self.leave_sketch_workspace()
            if not manager.profiles:
                try:
                    if not manager.prepare_selected_face_profile():
                        QtWidgets.QMessageBox.information(self.window, 'Revolve',
                            'Select planar faces or show closed profiles via the sketch in the Timeline.')
                        return
                except ValueError as exc:
                    QtWidgets.QMessageBox.warning(self.window, 'Revolve', str(exc))
                    return
            def revolve_selected(index):
                axis = manager.selected_revolution_axis(index)
                dialog = RevolveDialog(manager, manager.extrusion_profile_indices() or (index,), self.window, axis=axis,
                                       allow_active_component=True, hidden_body_ids=self.hidden_extrude_body_ids(),
                                       translate=getattr(getattr(self, 'shell_language', None), 'text', None))
                self.show_scene_operation(dialog, "Revolve")
            if manager.selected_profile_index is not None:
                revolve_selected(manager.selected_profile_index)
            else:
                manager.request_profile_selection(revolve_selected)

        def sketch_solid(dialog_type, title):
            manager = self.action_manager
            try:
                if manager.sketch_editing:
                    self.disable_active_tool()
                    manager.exit_sketch_mode()
                    self.leave_sketch_workspace()
                if manager.parametric_graph is None or manager.selecting_sketch_plane:
                    raise ValueError(f'Finish the parametric sketches before starting {title}.')
                translate = getattr(getattr(self, 'shell_language', None), 'text', None)
                if dialog_type is SweepDialog:
                    dialog = SweepDialog(manager, self.window, hidden_body_ids=self.hidden_extrude_body_ids() or (),
                                         hidden_surface_ids=getattr(getattr(self,'surface_body_scene',None),'hidden',()),
                                         translate=translate)
                elif dialog_type is LoftDialog:
                    dialog = LoftDialog(manager, self.window, translate=translate,
                                        hidden_body_ids=self.hidden_extrude_body_ids() or ())
                else:
                    dialog = dialog_type(manager, self.window)
                self.show_scene_operation(dialog, title)
            except (ValueError, RuntimeError) as exc:
                QtWidgets.QMessageBox.warning(self.window, title, str(exc))

        pattern_commands = [
            ("rectangular_pattern", "Rectangular pattern", lambda: transform_model("rectangular")),
            ("circular_pattern", "Circular pattern", lambda: transform_model("circular")),
            ("path_pattern", "Pattern on Path", self.open_path_pattern),
            ("face_pattern", "Pattern Selected Faces", self.open_face_pattern),
            ("feature_pattern", "Pattern Features", self.open_feature_pattern),
            ("construction_pattern", "Construction Pattern", self.open_construction_pattern),
            ("spatial_component_pattern", "Component Pattern…", self.open_spatial_component_pattern),
            ("rectangular_component_pattern", "Rectangular Component Pattern", self.open_component_pattern),
            ("circular_component_pattern", "Circular Component Pattern",
             lambda: self.open_component_pattern(circular=True)),
            ("path_component_pattern", "Component Pattern on Path",
             lambda: self.open_component_pattern(along_path=True)),
        ]
        pattern_keys = tuple(command[0] for command in pattern_commands)
        migrate_ribbon_command_pin(getattr(self, 'settings', None), 'emboss', 'toolbar/solid/modify',
                                   'toolbar/solid/create', ('sketch', 'extrude', 'revolve', 'sweep', 'loft', 'hole'))
        self.ribbon_group(top_layout, 'create', "Create", [
            ("sketch", "Create sketch", self.open_sketch_command),
            ("new_component", "New Component…", self.new_component),
            ("base_feature", "Create Base Feature", self.open_base_feature),
            ("create_form", "Create Form", self.enter_form_workspace),
            ("extrude", "Extrude", extrude),
            ("revolve", "Revolve", revolve),
            ("sweep", "Sweep", lambda: sketch_solid(SweepDialog, 'Sweep')),
            ("linear_solid_sweep", "Solid Sweep…", self.open_linear_solid_sweep),
            ("loft", "Loft", lambda: sketch_solid(LoftDialog, 'Loft')),
            ("pipe", "Pipe", self.open_pipe),
            ("coil", "Coil", self.open_coil),
            ("boundary_fill", "Boundary Fill", self.open_boundary_fill),
            ("hole", "Hole", lambda: solid_feature("hole")),
            ("emboss", "Emboss", self.open_native_emboss),
            ("box", PRIMITIVE_NAMES["box"], lambda: self.open_primitive_command("box")),
            ("cylinder", PRIMITIVE_NAMES["cylinder"], lambda: self.open_primitive_command("cylinder")),
            ("sphere", PRIMITIVE_NAMES["sphere"], lambda: self.open_primitive_command("sphere")),
            ("cone", PRIMITIVE_NAMES["cone"], lambda: self.open_primitive_command("cone")),
            ("torus", PRIMITIVE_NAMES["torus"], lambda: self.open_primitive_command("torus")),
            ("placed_primitive", "Placed Primitive…", self.open_placed_primitive),
            ("spatial_sketch", "3D Sketch", self.open_spatial_sketch),
        ] + pattern_commands, {"sketch", "extrude", "revolve", "sweep", "loft", "hole"},
            wide=('rectangular_pattern', 'circular_pattern', 'pipe', 'coil', 'emboss'),
            families=(('Pattern', pattern_keys),),
            moved_pins=(('toolbar/solid/modify', pattern_keys, ()),))

        def transform_model(kind):
            manager = self.action_manager
            if manager.pending_sketch or manager.sketch_editing or manager.selecting_sketch_plane:
                QtWidgets.QMessageBox.information(self.window, "Modify", "Finish the current sketch and solid operation first.")
                return
            if manager.current_part is None and kind != 'move':
                QtWidgets.QMessageBox.information(self.window, "Modify", "Create or import a solid body first.")
                return
            if kind == 'move':
                browser = getattr(self, 'model_browser', None)
                selected_moves = getattr(browser, 'selected_move_occurrences', None)
                if callable(selected_moves):
                    occurrences = selected_moves()
                    if isinstance(occurrences, tuple):
                        if not occurrences:
                            tr = getattr(getattr(self, 'shell_language', None), 'text', str)
                            self.report_status(tr('Select only components or only bodies for Move/Copy.'))
                            return
                        from UI.main.component_position_set import position_components
                        return position_components(self, occurrences, rigid=True)
            if kind in ('rectangular', 'circular') and manager.parametric_graph is not None:
                self.open_body_pattern(kind)
                return
            translate = getattr(getattr(self, 'shell_language', None), 'text', None)
            dialog = TransformDialog(manager, 'move' if kind == 'align' else kind, self.window,
                                     translate=translate, align=kind == 'align',
                                     open_faces=self.switch_move_copy_to_faces if kind == 'move' else None)
            self.show_scene_operation(dialog, "Modify")

        def solid_feature(kind):
            manager = self.action_manager
            if manager.pending_sketch or manager.sketch_editing or manager.selecting_sketch_plane:
                QtWidgets.QMessageBox.information(self.window, "Modify", "Finish the current sketch and solid operation first.")
                return
            if manager.current_part is None:
                self.report_status("Create or import a solid body first.")
                return
            if kind == 'chamfer_selected':
                dialog = ChamferDialog(manager, self.window)
            elif kind == 'shell':
                dialog = ShellDialog(manager, self.model_browser, self.window,
                                     translate=getattr(getattr(self, 'shell_language', None), 'text', str))
            else:
                dialog = SolidFeatureDialog(manager, kind, self.window)
            self.show_scene_operation(dialog, "Modify")

        def solid_detail(kind):
            manager = self.action_manager
            if manager.pending_sketch or manager.sketch_editing or manager.selecting_sketch_plane:
                self.report_status('Finish the active sketch before modifying the solid.')
                return
            if manager.current_part is None:
                self.report_status('Create a solid body first.')
                return
            if kind in ('rib', 'web', 'emboss') and manager.parametric_graph is None:
                self.report_status('Use a parametric sketch as the source for this operation.')
                return
            dialog = (DraftDialog(manager, self.model_browser, self.window,
                                   translate=getattr(getattr(self, 'shell_language', None), 'text', str)) if kind == 'draft'
                      else SolidDetailDialog(manager, kind, self.window, settings=self.settings if kind == 'thread' else None))
            if kind == 'press_pull' and dialog.picking_geometry:
                self.plotter.setFocus()
            self.show_scene_operation(dialog, SOLID_DETAIL_TITLES[kind])

        def combine():
            manager = self.action_manager
            if manager.pending_sketch or manager.sketch_editing or manager.selecting_sketch_plane:
                return
            if manager.current_part is None or len(manager.current_part.solids()) < 2:
                self.report_status('Combine requires at least two solid bodies.')
                return
            translate = getattr(getattr(self, 'shell_language', None), 'text', None)
            try:
                dialog = CombineDialog(manager, self.window, translate=translate)
            except ValueError as exc:
                self.report_status((translate or str)(str(exc)))
                return
            self.show_scene_operation(dialog, 'Combine')

        def modify_face_edges(kind):
            manager = self.action_manager
            faces = list(manager.current_part.faces())
            indices = manager.selected_face_ids or {manager.selected_face_id}
            selected = [edge for i in indices if 0 <= i < len(faces) for edge in faces[i].edges()]
            manager.selected_edge_indices = {i for i, edge in enumerate(manager.current_part.edges())
                                             if any(edge.is_same(candidate) for candidate in selected)}
            solid_feature(kind + '_selected')

        self.scene_context_commands = {
            'extrude': extrude,
            **{name: (lambda key=name: solid_feature(key)) for name in ('fillet_selected', 'chamfer_selected', 'hole', 'shell')},
            'fillet_faces': lambda: modify_face_edges('fillet'),
            'chamfer_faces': lambda: modify_face_edges('chamfer'),
            'move': lambda: transform_model('move'),
        }

        def delete_selected_body():
            manager = self.action_manager
            if manager.parametric_graph is not None:
                from UI.main.remove_objects import remove_from_model
                indices = tuple(index for kind, index in manager.project_selection.keys() if kind == 'body')
                if not indices and (index := manager.selected_body_index()) is not None:
                    indices = (index,)
                return remove_from_model(self, indices=indices)
            if not self.require_snapshot_mode():
                return
            manager = self.action_manager
            if manager.pending_sketch or manager.sketch_editing or manager.selecting_sketch_plane:
                QtWidgets.QMessageBox.information(self.window, "Delete body", "Finish the current sketch and solid operation first.")
                return
            if manager.selected_body_index() is None:
                QtWidgets.QMessageBox.information(self.window, "Delete body", "Select a body by clicking one of its faces.")
                return
            answer = QtWidgets.QMessageBox.question(self.window, "Delete body", "Delete the selected body? You can undo this operation.")
            if answer == QtWidgets.QMessageBox.Yes:
                try:
                    manager.delete_selected_body()
                except Exception as exc:
                    QtWidgets.QMessageBox.warning(self.window, "Delete body", str(exc))

        self.ribbon_group(top_layout, 'modify', "Modify", [
            ("press_pull", "Press Pull", self.open_press_pull),
            ("fillet_selected", "Fillet", lambda: solid_feature("fillet_selected")),
            ("chamfer_selected", "Chamfer", lambda: solid_feature("chamfer_selected")),
            ("shell", "Shell", lambda: solid_feature("shell")),
            ("combine", "Combine", combine),
            ("move", "Move / Copy", lambda: transform_model("move")),
            ("move_to_component", "Move to Component…", self.transfer_component_bodies),
            ("align", "Align", lambda: transform_model("align")),
            ("draft", "Draft", lambda: solid_detail('draft')),
            ("offset_face", "Offset Face", lambda: solid_detail('press_pull')),
            ("offset_face_sets", "Offset Face Sets", self.open_offset_face_sets),
            ("split_face", "Split Face", self.open_split_face_command),
            ("split_body", "Split Body", self.open_split_body_command),
            ("split_body_planes", "Split Body by Planes", self.open_split_body_by_planes),
            ("split_body_mixed", "Split Body with Multiple Tools", self.open_split_body_mixed),
            ("replace_face", "Replace Face", lambda: self.open_face_edit('replace_face')),
            ("delete_face_heal", "Delete Face (Heal)", lambda: self.open_face_edit('delete_face_heal')),
            ("remove_feature", "Remove Feature", self.remove_feature),
            ("move_planar_faces", "Move Faces", lambda: self.open_face_edit('move_planar_faces')),
            ("scale", "Scale bodies", lambda: transform_model("scale")),
            ("scale_referenced", "Scale with Reference…", self.open_referenced_scale),
            ("appearance", "Appearance", lambda: self.open_appearance()),
            ("physical_material", "Physical Material", lambda: self.open_physical_material()),
            ("mirror", "Mirror bodies", lambda: transform_model("mirror")),
            ("component_mirror", "Mirror Component", self.open_mirror_component),
            ("entity_mirror", "Mirror selected objects", self.open_entity_mirror),
            ("fillet_all", "Fillet all edges", lambda: solid_feature("fillet")),
            ("chamfer_all", "Chamfer all edges", lambda: solid_feature("chamfer")),
            ("offset_solid", "Offset solid", lambda: solid_feature("offset")),
            ("thread", "Thread", lambda: solid_detail('thread')),
            ("rib", "Rib", lambda: self.open_reinforcement('rib')),
            ("web", "Web", lambda: self.open_reinforcement('web')),
            ("delete_body", "Remove selected bodies", delete_selected_body),
        ], {"move", "press_pull", "fillet_selected", "chamfer_selected", "shell", "combine"},
            wide=('split_body', 'mirror', 'thread', 'align', 'scale'))

        self.ribbon_group(top_layout, 'assemble', "Assemble", [
            ("joint_origin", "Joint Origin…", self.create_joint_origin),
            ("joint_origin_between_faces", "Joint Origin Between Faces…", self.create_joint_between_faces),
            ("joint_origin_edge_intersection", "Joint Origin at Edge Intersection (Root XYZ)…",
             self.create_joint_edge_intersection),
            ("joint_origin_circle_center", "Joint Origin at Circular Center…", self.create_joint_circle_center),
            ("joint_origin_face_center", "Joint Origin at Planar Face Center…", self.create_joint_face_center),
            ("rigid_joint_aligned", "Rigid Joint…", self.create_rigid_joint),
            ("rigid_joint_as_built", "As-Built Rigid Joint…", self.create_as_built_joint),
            ("revolute_joint_circle", "Revolute Joint…", self.create_revolute_joint),
            ("slider_joint_axis", "Slider Joint…", self.create_slider_joint),
            ("cylindrical_joint_axis", "Cylindrical Joint…", self.create_cylindrical_joint),
            ("pin_slot_joint_orthogonal", "Pin-Slot Joint…", self.create_pin_slot_joint),
            ("planar_joint_face", "Planar Joint…", self.create_planar_joint),
            ("ball_joint_center", "Ball Joint…", self.create_ball_joint),
            ("rigid_group_native", "Rigid Group…", self.create_rigid_group),
            ("contact_settings", "Contact Settings", self.open_contact_settings),
            ("motion_link_scalar_pair", "Motion Link…", self.open_motion_link),
            ("tangent_slider_relationship", "Tangent Relationship…", self.open_tangent_relationship),
            ("animate_model", "Animate Model…", self.animate_assembly),
            ("assembly_pose_preset", "Assembly Position Presets…", self.open_position_presets),
        ], {"rigid_joint_aligned", "rigid_joint_as_built"},
            wide=('joint_origin', 'revolute_joint_circle', 'slider_joint_axis', 'rigid_group_native',
                  'motion_link_scalar_pair', 'animate_model'))

        self.ribbon_group(top_layout, 'configure', "Configure", [
            ("parametric_parameters", "Edit named parameters", self.edit_graph_parameters),
            ("document_units", "Document Units", self.choose_document_units),
            ("compute_all", "Compute All", self.compute_all),
            ("timeline_compute_time", "Timeline Compute Time…", self.show_timeline_compute_time),
        ], {"parametric_parameters", "compute_all"}, wide=('document_units', 'timeline_compute_time'))

        def create_offset_plane():
            manager = self.action_manager
            if manager.parametric_graph is not None or manager.current_part is None:
                return self.open_offset_plane()
            if manager.sketch_editing or manager.selecting_sketch_plane:
                QtWidgets.QMessageBox.information(self.window, "Offset plane", "Finish the active sketch or plane selection first.")
                return
            bases = ["XY", "XZ", "YZ", "Selected planar face"]
            default = 3 if manager.current_part is not None and manager.selected_face_id >= 0 else 0
            base, ok = self.panel_inputs.getItem(self.window, "Offset plane", "Base plane:", bases, default, False)
            if not ok:
                return
            unit = manager.document_units
            scale = LENGTH_UNITS[unit]
            offset, ok = self.panel_inputs.getDouble(self.window, "Offset plane", f"Offset ({unit})",
                                                    10 / scale, -1e6 / scale, 1e6 / scale, 4)
            if ok:
                offset *= scale
                try:
                    if base == "Selected planar face":
                        manager.create_plane_from_selected_face(offset)
                    else:
                        manager.create_offset_plane(base, offset)
                except ValueError as exc:
                    QtWidgets.QMessageBox.warning(self.window, "Offset plane", str(exc))

        def toggle_construction_planes():
            manager = self.action_manager
            if not manager.construction_planes:
                self.window.statusBar().showMessage("There are no construction planes.", 3000)
                return
            if manager.sketch_editing:
                self.window.statusBar().showMessage("Finish the sketch before showing construction planes.", 3000)
                return
            actors = [manager.plotter.actors.get(plane["name"]) for plane in manager.construction_planes]
            visible = any(actor is not None and actor.GetVisibility() for actor in actors)
            manager.set_construction_planes_visible(not visible)
            manager.plotter.render()

        self.ribbon_group(top_layout, 'construct', "Construct", [
            ("plane", "Offset plane", create_offset_plane),
            ("plane_three_points", "Plane Through Three Points", lambda: self.create_construction('three_points')),
            ("plane_two_edges", "Plane Through Two Edges", lambda: self.create_construction('two_edges')),
            ("plane_perpendicular", "Perpendicular Plane", lambda: self.create_construction('perpendicular_plane')),
            ("user_coordinate_system", "User Coordinate System", self.open_user_coordinate_system),
            ("plane_along_path", "Plane Along Path", self.open_plane_along_path),
            ("point_along_path", "Point Along Path", self.open_point_along_path),
            ("plane_midplane", "Midplane", lambda: self.create_construction('midplane')),
            ("plane_angle", "Plane at Angle", lambda: self.create_construction('angle')),
            ("plane_tangent", "Tangent Plane", lambda: self.create_construction('tangent')),
            ("axis_two_points", "Axis Through Two Points", lambda: self.create_construction('two_points')),
            ("axis_two_planes", "Axis Through Two Planes", lambda: self.create_construction('axis_two_planes')),
            ("axis_normal_through_point", "Axis Perpendicular To Face", lambda: self.create_construction('axis_normal_through_point')),
            ("axis_geometry", "Construction Axis", lambda: self.create_construction('axis_from_geometry')),
            ("datum_point", "Construction Point", lambda: self.create_construction('point')),
            ("point_edge_plane", "Point At Edge and Plane", lambda: self.create_construction('point_edge_plane')),
            ("point_center", "Point At Center", lambda: self.create_construction('point_center')),
            ("point_three_planes", "Point Through Three Planes", lambda: self.create_construction('point_three_planes')),
            ("point_two_edges", "Point Through Two Edges", lambda: self.create_construction('point_two_edges')),
            ("point_extended_edges", "Extended Edge Intersection", self.open_extended_line_point),
            ("point_extended_arc", "Arc Extension to Straight Edge", self.open_extended_arc_point),
            ("plane_visibility", "Show / hide construction planes", toggle_construction_planes),
        ], {"plane"}, wide=('plane_midplane', 'plane_angle', 'plane_three_points', 'axis_geometry',
                             'datum_point', 'plane_tangent', 'user_coordinate_system'))

        def import_solid():
            from UI.model.project_insert import append_frozen_solids, insert_step
            from UI.main.geometry_jobs import LARGE_STEP, import_step_async, process
            if getattr(self, '_step_job', None) is not None:
                self.report_status('Importing STEP…')
                return
            manager = self.action_manager
            if not self.documents.can_edit_for_project_drop():
                self.report_status('Finish the current sketch and solid operation first.')
                return
            if manager.active_component_occurrence is not None:
                self.report_status(self._component_context_notice())
                return
            tr = self.shell_language.text
            process.prewarm()
            path, _ = QtWidgets.QFileDialog.getOpenFileName(
                self.window, tr('Import STEP or IGES'), '', tr('Solid models (*.step *.stp *.iges *.igs)'))
            if not path:
                return
            try:
                iges = Path(path).suffix.casefold() in {'.igs', '.iges'}
                title = 'Import IGES' if iges else 'Import STEP'
                title = f'{tr(title)} · {Path(path).name}'[:128]
                if iges:
                    append_frozen_solids(manager, import_iges_body(path), title)
                elif Path(path).stat().st_size >= LARGE_STEP or manager.reusable_display() is not None:
                    return import_step_async(self, path, title)
                else:
                    insert_step(manager, path, title)
                self.window.statusBar().showMessage(f"Imported: {path}", 5000)
            except Exception as exc:
                self.report_status(str(exc))

        def save_model_snapshot():
            self.documents.save()

        def open_model_snapshot(recover=False):
            if recover:
                self.documents.open_recovery()
            else:
                self.documents.open_file()

        def convert_legacy_model():
            try:
                self.action_manager.convert_legacy_model()
            except Exception as exc:
                QtWidgets.QMessageBox.warning(self.window, 'Convert model', str(exc))
                return
            QtWidgets.QMessageBox.information(self.window, 'Convert model',
                'The existing solid is now a frozen base feature. Earlier operations cannot be reconstructed; Undo restores the previous snapshot history.')

        from UI.main.portable_project_dialog import export_current_package, open_project_package
        from UI.main.fusion_archive_dialog import export_fusion_archive
        from UI.main.named_project_versions_dialog import open_named_versions, promote_named_version, save_named_version
        from UI.main.drawing_child_dialog import open_drawing_child
        from UI.main.drawing_annotation_editor import open_drawing_annotations
        from UI.main.drawing_dimension_dialog import open_drawing_dimensions
        from UI.main.drawing_flat_pattern import new_flat_pattern_drawing, update_flat_pattern_drawing
        from UI.main.drawing_table_csv_dialog import export_drawing_table_csv
        from UI.main.drawing_sheet_dialog import open_drawing_sheet
        from UI.main.drawing_from_design import (add_projected_drawing_view, drawing_from_design,
                                                  export_drawing_pdf, export_drawing_svg, update_drawing_source, update_drawing_views)
        self.add_menu_commands(self.file_menu, [
            ("parametric_new", "New parametric model", self.new_parametric_model),
            ("parametric_add", "Add parametric feature", self.add_graph_feature),
            ("parametric_parameters", "Edit named parameters", self.edit_graph_parameters),
            ("parametric_convert", "Convert legacy model to parametric", convert_legacy_model),
            ("new", "New Project", lambda: self.documents.new()),
            ("new_design_type", "Choose Design Type…", lambda: self.documents.choose_new()),
            ("save", "Save model", save_model_snapshot),
            ("save_as", "Save model as…", lambda: self.documents.save(save_as=True)),
            ("export", "Export…", lambda: export_file(self)),
            ("derive_to_new", "Derive to New Design…", lambda: self.run_browser_command('derive_to_new')),
            ("drawing_from_design", "Drawing From Design…", lambda: drawing_from_design(self)),
            ("drawing_from_flat_pattern", "Drawing From Flat Pattern…", lambda: new_flat_pattern_drawing(self)),
            ("drawing_update_flat_source", "Update Flat Drawing Source…", lambda: update_flat_pattern_drawing(self)),
            ("drawing_projected_view", "Projected Drawing View…", lambda: add_projected_drawing_view(self)),
            ("drawing_section_view", "Section Drawing View…", lambda: open_drawing_child(self, section=True)),
            ("drawing_detail_view", "Detail Drawing View…", lambda: open_drawing_child(self, section=False)),
            ("drawing_overall_dimensions", "Drawing Dimensions…", lambda: open_drawing_dimensions(self)),
            ("drawing_annotations", "Drawing Annotations…", lambda: open_drawing_annotations(self)),
            ("drawing_update", "Update Drawing", lambda: update_drawing_views(self)),
            ("drawing_update_source", "Update Drawing Source…", lambda: update_drawing_source(self)),
            ("drawing_review_sheet", "View Drawing Sheet…", lambda: open_drawing_sheet(self)),
            ("open", "Open model", open_model_snapshot),
            ("named_version_save", "Save Named Version…", lambda: save_named_version(self)),
            ("named_version_open", "Open Named Version…", lambda: open_named_versions(self)),
            ("named_version_promote", "Promote Local Version…", lambda: promote_named_version(self)),
            ("open_native_package", "Open FluentCAD Package…", lambda: open_project_package(self)),
            ("recovery_save", "Save Recovery Snapshot", lambda: self.recovery.save_now()),
            ("recover", "Recover model", lambda: open_model_snapshot(recover=True)),
            ("document_units", "Document Units", self.choose_document_units),
            ("import", "Import STEP or IGES as new body", import_solid),
            ("insert_mesh", "Insert Mesh", self.open_mesh_import),
            ("import_dxf", "Import Sketch DXF", self.import_dxf),
            ("insert_canvas", "Insert Canvas…", lambda: self.canvas_images.insert()),
            ("canvas_settings", "Canvas Settings…", lambda: self.canvas_images.settings()),
            ("calibrate_canvas", "Calibrate Canvas…", lambda: self.canvas_images.calibrate_in_viewport()),
            ("fit_canvas", "Fit Canvas", lambda: self.canvas_images.fit()),
            ("insert_svg", "Insert SVG as Sketch…", self.insert_svg),
        ])
        # Keep format-specific command IDs searchable without duplicating
        # the File menu. Each command selects a page in the same dialog.
        export_commands = QtWidgets.QMenu(self.file_menu)
        self.add_menu_commands(export_commands, [
            ("drawing_export_svg", "Export Drawing SVG…", lambda: export_drawing_svg(self)),
            ("drawing_export_pdf", "Export Drawing PDF…", lambda: export_drawing_pdf(self)),
            ("drawing_export_circular_csv", "Export Circular Tables CSV…", lambda: export_drawing_table_csv(self)),
            ("export_native_package", "Export FluentCAD Package…", lambda: export_current_package(self)),
            ("export_step", "Export STEP", lambda: export_step_command(self)),
            ("export_fusion_archive", "Export Fusion Archive…", lambda: export_fusion_archive(self)),
            ("save_as_mesh", "Save As Mesh…", lambda: save_mesh_command(self)),
            ("capture_image", "Capture Image…", lambda: capture_image_command(self)),
            ("export_dxf", "Export Sketch DXF", self.export_dxf),
        ])
        self.global_actions.extend(self.file_menu.actions())
        self.global_actions.extend(export_commands.actions())

        def inspect_selection():
            manager = self.action_manager
            face = None
            if manager.selected_profile_index is not None and manager.selected_profile_index < len(manager.profiles):
                face = manager.profiles[manager.selected_profile_index]["face"]
            elif manager.current_part is not None and manager.selected_face_id >= 0:
                faces = list(manager.current_part.faces())
                if manager.selected_face_id < len(faces):
                    face = faces[manager.selected_face_id]
            try:
                data = measure_face(face)
                unit = manager.document_units
                scale = LENGTH_UNITS[unit]
                center = ", ".join(f"{value / scale:.4f}" for value in data["center"])
                QtWidgets.QMessageBox.information(self.window, "Inspect selection",
                    f"Surface: {data['geometry']}\nArea: {data['area'] / scale**2:.4f} {unit}²\n"
                    f"Perimeter: {data['perimeter'] / scale:.4f} {unit}\nCenter: ({center})")
            except ValueError as exc:
                QtWidgets.QMessageBox.information(self.window, "Inspect selection", str(exc))

        def inspect_model():
            try:
                data = measure_model(self.action_manager.current_part)
                unit = self.action_manager.document_units
                scale = LENGTH_UNITS[unit]
                dimensions = " × ".join(f"{value / scale:.4f}" for value in data["dimensions"])
                QtWidgets.QMessageBox.information(self.window, "Inspect model",
                    f"Bodies: {data['bodies']}\nVolume: {data['volume'] / scale**3:.4f} {unit}³\n"
                    f"Surface area: {data['area'] / scale**2:.4f} {unit}²\nBounds: {dimensions} {unit}")
            except ValueError as exc:
                QtWidgets.QMessageBox.information(self.window, "Inspect model", str(exc))

        def inspect_edges():
            try:
                manager = self.action_manager
                data = measure_edges(manager.current_part, manager.selected_edge_indices)
                edge_types = ", ".join(data["types"])
                unit = manager.document_units
                scale = LENGTH_UNITS[unit]
                QtWidgets.QMessageBox.information(self.window, "Inspect edges",
                    f"Edges: {data['count']}\nTotal length: {data['length'] / scale:.4f} {unit}\nTypes: {edge_types}")
            except ValueError as exc:
                QtWidgets.QMessageBox.information(self.window, "Inspect edges", str(exc))

        self.ribbon_group(top_layout, 'inspect', "Inspect", [
            ("inspect", "Measure", self.open_measure),
            ("section_analysis", "Section Analysis", lambda: self.inspect_solid_analysis('section')),
            ("inspect_face", "Measure selected face or profile", inspect_selection),
            ("inspect_model", "Measure model", inspect_model),
            ("inspect_edges", "Measure selected edges", inspect_edges),
            ("inspect_body", "Body Properties", lambda: self.show_body_properties()),
            ("interference", "Interference", lambda: self.inspect_solid_analysis('interference')),
            ("center_of_mass", "Center of Mass", lambda: self.inspect_solid_analysis('mass')),
            ("draft_analysis", "Draft Analysis", lambda: self.inspect_solid_analysis('draft')),
            ("zebra_analysis", "Zebra Analysis", lambda: self.inspect_solid_analysis('zebra')),
            ("environment_analysis", "Environment Map Analysis", lambda: self.inspect_solid_analysis('environment')),
            ("curvature_analysis", "Curvature Map Analysis", lambda: self.inspect_solid_analysis('curvature')),
            ("comb_analysis", "Curvature Comb Analysis", lambda: self.inspect_solid_analysis('comb')),
            ("isocurve_analysis", "Isocurve Analysis", lambda: self.inspect_solid_analysis('isocurve')),
        ], {"inspect", "section_analysis"},
            wide=('interference', 'center_of_mass', 'inspect_body', 'draft_analysis', 'zebra_analysis',
                  'curvature_analysis'))

        self.ribbon_group(top_layout, 'insert', "Insert", [
            ("external_component", "Insert External Component…", lambda: self.run_browser_command('insert_external_component')),
            ("derive_solid", "Insert Derive…", lambda: self.run_browser_command('insert_derive')),
            ("derive_sketch", "Insert Derived Sketch…", lambda: self.run_browser_command('insert_derived_sketch')),
            ("derive_parameter_pin", "Insert Derived User Parameters…", lambda: self.run_browser_command('insert_derived_parameters')),
            ("import", "Import STEP or IGES as new body", import_solid),
            ("insert_canvas", "Insert Canvas…", lambda: self.canvas_images.insert()),
            ("insert_mesh", "Insert Mesh", self.open_mesh_import),
            ("import_dxf", "Import Sketch DXF", self.import_dxf),
            ("insert_svg", "Insert SVG as Sketch…", self.insert_svg),
        ], {"external_component", "import", "insert_canvas", "insert_mesh"},
            wide=('insert_svg', 'derive_solid', 'derive_parameter_pin'))
        self.ribbon_group(top_layout, 'select', "Select", [
            ("clear_selection", "Clear selection", lambda: self.action_manager.clear_scene_selection()),
            ("invert_selection", "Invert Selection", self.invert_view_selection),
            ("selection_filters", "Selection Filters", self.edit_selection_filters),
            ("select_by_boundary", "Select by Boundary…", lambda: select_boundary_command(self)),
            ("seed_boundary", "Seed and Boundary…", lambda: select_seed_boundary(self)),
            ("select_by_name", "Select by Name…", lambda: select_named_command(self, 'name')),
            ("select_by_size", "Select by Size…", lambda: select_named_command(self, 'size')),
            ("save_selection_set", "Save Selection Set…", lambda: self.selection_sets.save_selected()),
            ("manage_selection_sets", "Manage Selection Sets…", lambda: self.selection_sets.manage()),
        ], {"clear_selection"}, wide=('selection_filters', 'invert_selection', 'select_by_size',
                                      'save_selection_set', 'manage_selection_sets', 'seed_boundary'))

        def fit_view():
            self.plotter.reset_camera()
            self.plotter.render()

        def zoom_selection():
            manager = self.action_manager
            face = None
            if manager.selected_profile_index is not None and manager.selected_profile_index < len(manager.profiles):
                face = manager.profiles[manager.selected_profile_index]["face"]
            elif manager.current_part is not None and manager.selected_face_id >= 0:
                faces = list(manager.current_part.faces())
                if manager.selected_face_id < len(faces):
                    face = faces[manager.selected_face_id]
            if face is None:
                self.window.statusBar().showMessage("Select a profile or face first.", 3000)
                return
            box = face.bounding_box()
            bounds = (box.min.X, box.max.X, box.min.Y, box.max.Y, box.min.Z, box.max.Z)
            self.plotter.reset_camera(bounds=bounds)
            self.plotter.render()

        def zoom_selected_body():
            manager = self.action_manager
            index = manager.selected_body_index()
            if index is None:
                self.window.statusBar().showMessage("Select a body by clicking one of its faces.", 3000)
                return
            box = list(manager.current_part.solids())[index].bounding_box()
            bounds = (box.min.X, box.max.X, box.min.Y, box.max.Y, box.min.Z, box.max.Z)
            self.plotter.reset_camera(bounds=bounds)
            self.plotter.render()

        self.view_menu = QtWidgets.QMenu('Display Settings', self.window)
        self.add_menu_commands(self.view_menu, [
            ('fit', 'Zoom to fit', fit_view),
            ('zoom_selection', 'Zoom to selection', zoom_selection),
            ('zoom_selected_body', 'Zoom to selected body', zoom_selected_body),
            ('look_at_selection', 'Look at selected face', self.look_at_selection),
        ])
        self.global_actions.extend(self.view_menu.actions())
        # Keep the legacy Browser action and command-palette route.
        projection = QtGui.QAction(tool_icon('projection'), 'Toggle orthographic / perspective', self.window)
        projection.triggered.connect(lambda: self.view_controls.toggle_projection())
        self.command_actions['projection'] = projection
        self.global_actions.append(projection)

        self.view_menu.addSeparator()
        standard = self.view_menu.addMenu('Standard Views')
        keys = ('top', 'bottom', 'front', 'back', 'right', 'left', 'isometric')
        self.add_menu_commands(standard, [
            (f'standard_view_{name}', f'{name.title()} (Ctrl+Alt+{index})', lambda view=name: self.set_standard_view(view))
            for index, name in enumerate(keys, 1)
        ])
        self.global_actions.extend(standard.actions())

        from UI.main.viewport_panel_visibility import edit_viewport_panels
        appearance = self.view_menu.addMenu('Workspace Appearance')
        self.add_menu_commands(appearance, [
            ('theme_system', 'Theme: System', lambda: self.set_theme('system')),
            ('theme_light', 'Theme: Light', lambda: self.set_theme('light')),
            ('theme_dark', 'Theme: Dark', lambda: self.set_theme('dark')),
            ('preferences', 'Preferences…', self.open_preferences),
            ('viewport_panel_settings', 'Viewport Panels…', lambda: edit_viewport_panels(self)),
            ('reset_workspace', 'Reset workspace layout', self.reset_workspace_layout),
        ])
        self.global_actions.extend(appearance.actions())
        top_layout.addStretch(1)
        self.tool_tabs_widgets["solid"] = tool_bar
        return tool_bar
    
    def toggle_sketch_construction(self):
        self.change_sketch_linetype('standard' if self.action_manager.construction_mode else 'construction')

    def change_sketch_linetype(self, kind):
        manager = self.action_manager
        if not manager.sketch_editing:
            return
        tool = manager.active_tool
        try:
            if tool is not None and tool.type == 'line' and tool.is_drawing:
                current = 'construction' if tool.is_construction else 'centerline' if tool.is_centerline else 'standard'
                if kind != current:
                    # Retain existing segments, starting the next linetype at
                    # the exact same endpoint (normal coincidence rules apply).
                    if len(tool.points) > 1:
                        from UI.model.sketch_line_snap import line_point_name

                        chain = manager.get_current_sketch_data()['sketch_func']
                        index = next(index for index, current in enumerate(chain) if current is tool)
                        endpoint = tool.points[-1].copy()
                        reference = line_point_name(index, len(tool.points) - 1)
                        # Do not publish the first half on its own: the shared
                        # endpoint and both linetypes are committed together.
                        tool.stop_drawing()
                        manager.set_sketch_linetype(kind, apply_selection=False)
                        manager.activate_line_mode()
                        manager.active_tool.start_from(endpoint, reference)
                        self.set_ribbon_action(getattr(self, 'active_ribbon_action', None), manager.active_tool)
                    else:
                        manager.set_sketch_linetype(kind, apply_selection=False)
                        tool.is_construction = manager.construction_mode
                        tool.is_centerline = manager.centerline_mode
            else:
                self.disable_active_tool()
                manager.set_sketch_linetype(kind)
        except ValueError as exc:
            self.report_status(str(exc))
        self.update_tool_state()

    def create_finish_sketch_button(self):
        finish = QtWidgets.QToolButton()
        finish.setObjectName('finishSketch')
        ink = finish.palette()
        ink.setColor(QtGui.QPalette.WindowText, ink.highlightedText().color())
        finish.setIcon(chrome_icon('finish', ink))
        finish.setIconSize(QtCore.QSize(18, 18))
        finish.setText('Finish Sketch')
        finish.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        finish.setAccessibleName('Finish Sketch')
        finish.setToolTip('Finish the current sketch and find its profiles')
        finish.clicked.connect(self.finish_current_sketch)
        return finish

    def finish_current_sketch(self):
        manager = self.action_manager
        if not manager.sketch_editing:
            return
        if (spatial := getattr(manager, 'inline_spatial_session', None)) is not None and not spatial.finish():
            return
        self.disable_active_tool()
        try:
            manager.exit_sketch_mode()
        except Exception as exc:
            if not manager.history_edit_id or not self.offer_reference_repair(exc, finish_sketch=True):
                translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
                QtWidgets.QMessageBox.warning(self.window, translate('Sketch'), translate(str(exc)))
            return
        self.leave_sketch_workspace()
        if not manager.profiles and not manager.sketch_spatial_actors:
            manager.status_callback('Sketch finished. Connect the endpoints to create a closed profile.')

    def start_inline_spatial(self, kind):
        palette = getattr(self, 'sketch_palette', None)
        if palette is None or not palette.spatial_editor.enabled:
            return False
        self.disable_active_tool()
        try:
            if palette.spatial_editor.start(kind):
                self.plotter.setFocus()
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
        return True

    def create_scetch_tab(self):
        tool_bar, top_layout = self.ribbon_layout()
        self.sketch_actions = {}
        tool_bar.setProperty('sketchRibbon', True)
        
        def start_line():
            if not self.action_manager.sketch_editing:
                QtWidgets.QMessageBox.information(self.window, "Sketch", "Select a sketch plane first.")
                return
            self.disable_active_tool()
            if not self.start_inline_spatial('line'):
                self.action_manager.activate_line_mode()
        def start_circle(*, diameter=False):
            if not self.action_manager.sketch_editing:
                QtWidgets.QMessageBox.information(self.window, "Sketch", "Select a sketch plane first.")
                return
            self.disable_active_tool()
            self.action_manager.activate_circle_mode(diameter=diameter)
        def start_curve(*, tangent=False):
            if not self.action_manager.sketch_editing:
                QtWidgets.QMessageBox.information(self.window, "Sketch", "Select a sketch plane first.")
                return
            self.disable_active_tool()
            if tangent or not self.start_inline_spatial('arc'):
                self.action_manager.activate_curve_mode(tangent=tangent)
        def start_ellipse_arc():
            if not self.action_manager.sketch_editing:
                QtWidgets.QMessageBox.information(self.window, "Sketch", "Select a sketch plane first.")
                return
            self.disable_active_tool()
            self.action_manager.activate_ellipse_arc_mode()

        def start_spline(kind):
            if not self.action_manager.sketch_editing:
                QtWidgets.QMessageBox.information(self.window, 'Sketch', 'Select a sketch plane first.')
                return
            self.disable_active_tool()
            if kind != 'fit_spline' or not self.start_inline_spatial(kind):
                self.action_manager.activate_spline_mode(kind)

        def start_parametric_slot(method):
            try:
                getattr(scene_commands(), method)()
            except Exception as exc:
                QtWidgets.QMessageBox.warning(self.window, 'Slot', str(exc))
            
        def start_shape(kind):
            if not self.action_manager.sketch_editing:
                QtWidgets.QMessageBox.information(self.window, "Sketch", "Select a sketch plane first.")
                return
            self.disable_active_tool()
            self.action_manager.activate_straight_shape(kind)

        def start_point_circle(mode):
            if not self.action_manager.sketch_editing:
                QtWidgets.QMessageBox.information(self.window, "Sketch", "Select a sketch plane first.")
                return
            self.disable_active_tool()
            self.action_manager.activate_point_circle(mode)

        def start_tangent_circle(count):
            if not self.action_manager.sketch_editing:
                QtWidgets.QMessageBox.information(self.window, 'Sketch', 'Select a sketch plane first.')
                return
            self.disable_active_tool()
            try:
                self.action_manager.activate_tangent_circle(count)
            except (ValueError, RuntimeError) as exc:
                self.report_status(str(exc))

        def start_point():
            if not self.action_manager.sketch_editing:
                QtWidgets.QMessageBox.information(self.window, "Sketch", "Select a sketch plane first.")
                return
            self.disable_active_tool()
            self.action_manager.activate_sketch_point()

        def start_slot(mode):
            if not self.action_manager.sketch_editing:
                QtWidgets.QMessageBox.information(self.window, "Sketch", "Select a sketch plane first.")
                return
            self.disable_active_tool()
            self.action_manager.activate_slot(mode)

        def start_arc_variant(mode):
            if not self.action_manager.sketch_editing:
                QtWidgets.QMessageBox.information(self.window, "Sketch", "Select a sketch plane first.")
                return
            self.disable_active_tool()
            if mode == "center":
                self.action_manager.activate_center_arc()
            else:
                self.action_manager.activate_elliptical_arc()

        create_commands = [
            ("line", "Line", start_line),
            ("midpoint_line", "Midpoint line", lambda: start_shape("midpoint_line")),
            ("rectangle", "2-point rectangle", lambda: start_shape("rectangle")),
            ("center_rectangle", "Center rectangle", lambda: start_shape("center_rectangle")),
            ("three_point_rectangle", "3-point rectangle", lambda: start_shape("three_point_rectangle")),
            ("circle", "Center circle", start_circle),
            ("circle_center_diameter", "Center Diameter Circle", lambda: start_circle(diameter=True)),
            ("circle_2point", "2-point circle", lambda: start_point_circle("diameter")),
            ("circle_3point", "3-point circle", lambda: start_point_circle("three_point")),
            ("circle_tangent_2", "2-Tangent Circle", lambda: start_tangent_circle(2)),
            ("circle_tangent_3", "3-Tangent Circle", lambda: start_tangent_circle(3)),
            ("curve", "3-Point Arc", start_curve),
            ("center_arc", "Center Point Arc", lambda: start_arc_variant("center")),
            ("tangent_arc", "Tangent Arc", lambda: start_curve(tangent=True)),
            ("polygon", "Inscribed polygon", lambda: start_shape("polygon")),
            ("circumscribed_polygon", "Circumscribed polygon", lambda: start_shape("circumscribed_polygon")),
            ("edge_polygon", "Edge polygon", lambda: start_shape("edge_polygon")),
            ("spline", "Bezier spline", lambda: start_spline('spline')),
            ("fit_spline", "Fit Point Spline", lambda: start_spline('fit_spline')),
            ("control_point_spline", "Control Point Spline", lambda: start_spline('control_point_spline')),
            ("nurbs", "NURBS", lambda: start_spline('nurbs')),
            ("periodic_nurbs", "Periodic NURBS", lambda: start_spline('periodic_nurbs')),
            ("conic", "Conic Curve", lambda: start_spline('conic')),
            ("ellipse", "Ellipse", start_ellipse_arc),
            ("ellipse_arc", "Elliptical arc", lambda: start_arc_variant("ellipse")),
            ("point", "Point", start_point),
            ("slot", "Center-to-center slot", lambda: start_slot("center_to_center")),
            ("slot_overall", "Overall slot", lambda: start_slot("overall")),
            ("slot_center", "Center-point slot", lambda: start_slot("center_point")),
            ("slot_polyline", "Polyline slot", lambda: start_parametric_slot('create_polyline_slot')),
            ("slot_arc", "Arc slot", lambda: start_parametric_slot('create_arc_slot')),
            ("slot_spline", "Spline slot", lambda: start_parametric_slot('create_spline_slot')),
            ("slot_composite", "Composite curve slot", lambda: start_parametric_slot('create_composite_slot')),

        ]
        create_commands.extend([
            ('sketch_text', 'Text', self.edit_sketch_text),
            ('sketch_text_frame', 'Text Frame', lambda: self.edit_sketch_text(frame=True)),
            ('sketch_text_path', 'Text on Path', lambda: self.edit_sketch_text(on_path=True)),
        ])
        def start_dimension(mode):
            self.disable_active_tool()
            try:
                self.action_manager.start_sketch_dimension(mode, inline=self.start_inline_dimension_input)
            except (ValueError, RuntimeError) as exc:
                self.action_manager.status_callback(str(exc))

        dimension_commands = [
            ('dimension', 'Sketch Dimension', lambda: start_dimension('auto')),
            ('dimension_distance', 'Distance', lambda: start_dimension('distance')),
            ('dimension_horizontal', 'Horizontal distance', lambda: start_dimension('horizontal_distance')),
            ('dimension_vertical', 'Vertical distance', lambda: start_dimension('vertical_distance')),
            ('dimension_angle', 'Angle', lambda: start_dimension('angle')),
            ('dimension_line_angle', 'Line Direction Dimension', lambda: start_dimension('line_angle')),
            ('dimension_arc_sweep', 'Arc Sweep Dimension', lambda: start_dimension('arc_sweep')),
            ('dimension_radius', 'Radius', lambda: start_dimension('radius')),
            ('dimension_diameter', 'Diameter', lambda: start_dimension('diameter')),
            ('dimension_axis_diameter', 'Centerline Diameter', lambda: start_dimension('axis_diameter')),
            ('dimension_center_distance', 'Circle / Arc Center Distance', lambda: start_dimension('center_distance')),
            ('dimension_circle_tangent', 'Circle / Arc Tangent Distance', lambda: start_dimension('circle_tangent_distance')),
            ('dimension_ellipse_axis', 'Ellipse Semi-axis', lambda: start_dimension('ellipse_axis_radius')),
        ]

        project_commands = [
            ('project', 'Project Entities', lambda: self.start_sketch_link_command('project', 'entities')),
            ('project_vertex', 'Project vertices', lambda: self.start_sketch_link_command('project', 'vertex')),
            ('project_face', 'Project faces', lambda: self.start_sketch_link_command('project', 'face')),
            ('project_silhouette', 'Project body silhouette', lambda: self.start_sketch_link_command('project', 'body')),
            ('project_curve', 'Project curves from another sketch', lambda: self.start_sketch_link_command('project', 'sketch_curve')),
            ('project_surface', 'Project to Surface', self.start_sketch_surface_projection),
            ('project_vertex_surface', 'Project Vertex to Surface', self.start_sketch_vertex_projection),
            ('project_component_origin', 'Project Component Origin…', self.project_sketch_component_origin),
            ('project_independent_component_origin', 'Project Component Origin as Point…',
             lambda: self.project_sketch_component_origin(keep_link=False)),
            ('project_component_origins', 'Project Component Origins…',
             lambda: self.project_sketch_component_origin(batch=True)),
            ('intersection_curve', 'Intersection Curve', lambda: self.start_sketch_surface_projection(intersection=True)),
            ('intersection_sketch_pair', 'Intersection Curve from Sketches',
             lambda: self.start_sketch_surface_projection(sketch_pair=True)),
            ('intersection_face_pair', 'Intersection Curve from Faces',
             lambda: self.start_sketch_surface_projection(face_pair=True)),
            ('include', 'Include 3D Geometry — Edges', lambda: self.start_sketch_link_command('include', 'edge')),
            ('include_curve', 'Include 3D Geometry — Sketch curves', lambda: self.start_sketch_link_command('include', 'sketch_curve')),
            ('intersect', 'Intersect bodies', lambda: self.start_sketch_link_command('intersect', 'body')),
            ('intersect_face', 'Intersect faces', lambda: self.start_sketch_link_command('intersect', 'face')),
            ('intersect_edge', 'Intersect edges', lambda: self.start_sketch_link_command('intersect', 'edge')),
            ('manage_lost_projections', 'Manage Lost Projections…', self.manage_lost_projections),
            ('relink', 'Relink…', lambda: self.manage_sketch_link(relink=True)),
            ('break_link', 'Break Link…', lambda: self.manage_sketch_link(relink=False)),
        ]

        dimension_keys = tuple(command[0] for command in dimension_commands)
        project_keys = tuple(command[0] for command in project_commands)
        self.ribbon_group(
            top_layout, 'create', 'Create', create_commands + dimension_commands + project_commands,
            {'line', 'rectangle', 'circle', 'ellipse', 'spline', 'dimension'},
            families=(('Line', ('line', 'midpoint_line')),
                      ('Rectangle', ('rectangle', 'center_rectangle', 'three_point_rectangle')),
                      ('Circle', ('circle', 'circle_center_diameter', 'circle_2point', 'circle_3point',
                                  'circle_tangent_2', 'circle_tangent_3')),
                      ('Arc', ('curve', 'center_arc', 'tangent_arc')),
                      ('Polygon', ('polygon', 'circumscribed_polygon', 'edge_polygon')),
                      ('Spline', ('spline', 'fit_spline', 'control_point_spline', 'nurbs', 'periodic_nurbs')),
                      ('Ellipse', ('ellipse', 'ellipse_arc')),
                      ('Slot', ('slot', 'slot_overall', 'slot_center', 'slot_polyline', 'slot_arc',
                                'slot_spline', 'slot_composite')),
                      ('Text', ('sketch_text', 'sketch_text_frame', 'sketch_text_path')),
                      ('Dimension', dimension_keys), ('Project / Include', project_keys)),
            moved_pins=(('toolbar/sketch/dimension', dimension_keys, ('dimension',)),
                        ('toolbar/sketch/project', project_keys, ())),
            wide=('curve', 'polygon', 'slot', 'point', 'project', 'sketch_text', 'conic'),
        )
        self.sketch_tools = SketchToolSettings(self)
        self.start_sketch_move_command = lambda: self.sketch_tools.start('move')

        self.ribbon_group(top_layout, 'modify', 'Modify', [
            ('trim', 'Trim', lambda: self.sketch_tools.start('trim')),
            ('extend', 'Extend', lambda: self.sketch_tools.start('extend')),
            ('break', 'Break', lambda: self.sketch_tools.start('break')),
            ('blend', 'Blend Curve', lambda: self.sketch_tools.start('blend')),
            ('offset', 'Offset', lambda: self.sketch_tools.start('offset')),
            ('offset_copy', 'Offset copy', lambda: self.sketch_tools.start('offset_copy')),
            ('fillet_all', 'Fillet', lambda: self.sketch_tools.start('fillet')),
            ('chamfer_all', 'Chamfer', lambda: self.sketch_tools.start('chamfer')),
            ('mirror', 'Mirror', lambda: self.sketch_tools.start('mirror')),
            ('move', 'Move / Copy', self.start_sketch_move_command),
            ('scale', 'Scale', lambda: self.sketch_tools.start('scale')),
            ('rectangular_pattern', 'Rectangular Pattern', lambda: self.sketch_tools.start('rectangular')),
            ('circular_pattern', 'Circular Pattern', lambda: self.sketch_tools.start('circular')),
        ], {'trim', 'extend', 'offset', 'offset_copy'},
            wide=('fillet_all', 'chamfer_all', 'mirror', 'move', 'scale',
                  'rectangular_pattern', 'circular_pattern', 'break', 'blend'))

        def scene_commands():
            if not self.action_manager.sketch_editing:
                raise ValueError('Select a sketch plane first.')
            self.disable_active_tool()
            manager = self.action_manager
            if manager.history_edit_id is None:
                manager.promote_current_sketch()
            else:
                manager.flush_history_tools()
            from UI.main.scene_sketch_commands import SceneSketchCommands
            return SceneSketchCommands(manager, self.window, self.panel_inputs)

        def open_constraints():
            try:
                manager = self.action_manager
                if manager.sketch_editing and manager.history_edit_id is None and manager.parametric_graph is None and manager.current_part is not None:
                    from UI.main.constraint_dialog import ConstraintDialog
                    self.disable_active_tool()
                    self.panel_inputs.exec_dialog(ConstraintDialog(manager, self.window))
                    return
                commands = scene_commands()
                before = manager.history_edit_graph
                commands.create_constraint()
                if manager.history_edit_graph is not before:
                    manager.record_sketch_constraint_change(manager.history_edit_graph, before_graph=before)
            except (ValueError, RuntimeError) as exc:
                manager.status_callback(str(exc))

        def start_constraint(mode):
            self.disable_active_tool()
            manager = self.action_manager
            try:
                if getattr(getattr(self, 'shell_language', None), 'locale', None) == 'Russian':
                    manager.start_sketch_constraint(mode, russian=True)
                else:
                    manager.start_sketch_constraint(mode)
                if manager.sketch_modifier is not None:
                    manager.sketch_modifier.apply_preselection()
            except (ValueError, RuntimeError) as exc:
                manager.status_callback(str(exc))

        def remove_constraint():
            from UI.main.sketch_constraint_commands import remove_constraint as remove_from_sketch
            self.disable_active_tool()
            try:
                return remove_from_sketch(self)
            except (ValueError, RuntimeError) as exc:
                self.action_manager.status_callback(str(exc))

        from UI.model.scene_constraint_rules import SCENE_CONSTRAINTS
        order = [*CONSTRAINT_RIBBON_HELP, *(mode for mode in SCENE_CONSTRAINTS if mode not in CONSTRAINT_RIBBON_HELP)]
        titles = {'horizontal_vertical': 'Horizontal/Vertical', 'fixed': 'Fix/UnFix', 'midpoint': 'MidPoint'}
        self.ribbon_group(top_layout, 'constraints', 'Constraints', [
            ('constraint_' + mode, titles.get(mode, SCENE_CONSTRAINTS[mode]),
             lambda _checked=False, mode=mode: start_constraint(mode))
            for mode in order
        ] + [
            ('constraint', 'More constraints…', open_constraints),
            ('constraint_remove', 'Remove constraint…', remove_constraint),
        ], {'constraint_' + mode for mode in CONSTRAINT_RIBBON_HELP},
            wide=('constraint_remove', 'constraint_horizontal', 'constraint_vertical', 'constraint_tangent_internal'),
            trailing_separator=False)
        top_layout.addStretch(1)
        self.tool_tabs_widgets["sketch"] = tool_bar
        return tool_bar
    
    def edit_sketch_text(self, *, index=None, on_path=False, frame=False):
        manager = self.action_manager
        self.disable_active_tool()
        try:
            if manager.history_edit_id is None:
                manager.promote_current_sketch(allow_empty=True)
            else:
                manager.flush_history_tools()
            selected = manager._history_segment_selection() if on_path else ()
            if on_path and len(selected) != 1:
                raise ValueError('Select one curve segment in the scene for Text on Path.')
            dialog = SketchTextDialog(manager, self.window, index=index, path=selected[0] if selected else None, frame=frame)
            dialog.enable_scene_interaction()
            try:
                self.panel_inputs.exec_dialog(dialog)
            finally:
                if dialog.frame_canvas is not None:
                    dialog.frame_canvas.close()

        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))

    def review_legacy_cylinder_rail_upgrade(self, identifier):
        from UI.main.legacy_cylinder_rail_dialog import LegacyCylinderRailDialog
        from UI.model.legacy_cylinder_rail_review import review_legacy_cylinder_rails

        manager = self.action_manager
        translate = getattr(getattr(self, 'shell_language', None), 'text', str)
        graph, sketch_id = manager.history_edit_graph, manager.history_edit_id
        if not manager.sketch_editing or graph is None or sketch_id is None:
            return False

        def current():
            return (self.action_manager is manager and manager.sketch_editing and manager.history_edit_graph is graph
                    and manager.history_edit_id == sketch_id)

        try:
            self.disable_active_tool()
            if not current() or manager.merged_history_graph().to_data() != graph.to_data():
                raise ValueError('Finish the pending sketch edits before locking the intersection branches.')
            review = review_legacy_cylinder_rails(graph, sketch_id, identifier)
            dialog = LegacyCylinderRailDialog(review, manager, self.window, translate=translate)
            try:
                accepted = self.panel_inputs.exec_dialog(dialog) == QtWidgets.QDialog.Accepted
            finally:
                dialog.clear_preview()
                dialog.deleteLater()
            if not accepted:
                return False
            if not current() or manager.merged_history_graph().to_data() != graph.to_data():
                raise ValueError('The sketch changed. Review the current cylinder branches again.')
            candidate = review.apply(graph)
            manager.record_sketch_constraint_change(candidate)
            manager.history_edit_graph = candidate
            manager.history_selection = None
            manager.render_history_sketch()
            self.report_status(translate('Current cylinder branches locked. Their geometry and attached pipes were kept.'))
            return True
        except (ValueError, RuntimeError) as exc:
            self.report_status(translate(str(exc)))
            return False

    def manage_lost_projections(self, initial_id=None):
        from UI.main.lost_projection_dialog import LostProjectionDialog
        from UI.model.sketch_lost_projections import break_lost_projections, lost_projections, remove_lost_projections

        manager = self.action_manager
        if not manager.sketch_editing or manager.history_edit_id is None:
            self.report_status('Edit a sketch before managing its lost projections.')
            return False
        self.disable_active_tool()
        graph, sketch_id = manager.history_edit_graph, manager.history_edit_id
        rows = lost_projections(graph, sketch_id)
        if not rows:
            self.report_status('No unresolved projections in this sketch. Suppressed sources are not counted.')
            return False
        selected = list(manager.history_selection_items)
        segments = list(manager.history_selected_segments)

        def current():
            return manager.history_edit_graph is graph and manager.history_edit_id == sketch_id

        def highlight(identifiers):
            if current():
                manager.set_history_selection([('link', identifier) for identifier in identifiers])

        translate = getattr(getattr(self, 'shell_language', None), 'text', str)
        dialog = LostProjectionDialog(rows, self.window, highlight, translate=translate)
        for i, row in enumerate(rows):
            if row.identifier == initial_id:
                dialog.table.setCurrentItem(dialog.table.topLevelItem(i), 0, QtCore.QItemSelectionModel.ClearAndSelect)
                break
        try:
            accepted = self.panel_inputs.exec_dialog(dialog) == QtWidgets.QDialog.Accepted
            action, identifiers = dialog.action, dialog.identifiers
        finally:
            if current():
                manager.set_history_selection(selected, segments=segments)
            dialog.deleteLater()
        if not accepted or not current() or not identifiers:
            return False
        count = len(identifiers)
        try:
            if action == 'repair_direction':
                from UI.main.sketch_projection_direction_repair import SketchProjectionDirectionRepair

                editor = SketchProjectionDirectionRepair(manager, graph, sketch_id, identifiers, self.window, translate)
                try:
                    approved = self.panel_inputs.exec_dialog(editor) == QtWidgets.QDialog.Accepted
                    candidate = editor.candidate if approved and current() and editor.current() else None
                finally:
                    editor.clear_preview()
                    editor.deleteLater()
                if candidate is None:
                    return False
                manager.record_sketch_constraint_change(candidate)
                manager.history_edit_graph = candidate
                manager.history_selection = None
                manager.render_history_sketch()
                self.report_status(translate('Projection direction repaired. Source curves and faces were kept.'))
                return True
            if action == 'relink_group':
                selected_rows = {row.identifier: row for row in rows}
                if all(selected_rows[key].kind == 'component_origin' for key in identifiers):
                    return self.review_component_origin_placements(manager, graph, sketch_id, identifiers, translate)
                from UI.main.sketch_group_relink_panel import SketchGroupRelinkPanel
                from UI.model.sketch_group_relink_session import SketchGroupRelinkSession

                session = SketchGroupRelinkSession(manager, identifiers, translate)
                try:
                    panel = SketchGroupRelinkPanel(session, self.stop_sketch_modifier, self.plotter.setFocus, translate)
                    manager.sketch_modifier = session
                    self.show_sketch_modifier_panel(panel)
                except Exception:
                    session.close()
                    if manager.sketch_modifier is session:
                        manager.sketch_modifier = None
                    raise
                return True
            if action == 'relink':
                identifier, = identifiers
                row = next(item for item in rows if item.identifier == identifier)
                if row.kind == 'component_origin':
                    return self.review_component_origin_placements(manager, graph, sketch_id, (identifier,), translate)
                if row.surface_projection:
                    return self.start_sketch_surface_projection(repair_id=identifier)
                source_id = manager.preselected_sketch_link_source(row.kind, single=True)
                if source_id is None:
                    source_id = self.choose_sketch_link_source(row.kind, 'Relink Lost Projection')
                if not source_id or not current():
                    return False
                manager.start_sketch_link('project', row.kind, source_id, replace_id=identifier, repair_lost=True)
                return True
            if action == 'break':
                candidate = break_lost_projections(graph, sketch_id, identifiers)
                title = 'Break Lost Projection Link' if count == 1 else 'Break Lost Projection Links'
                message = ('Keep the last saved geometry as independent sketch geometry? It will not update from the source.'
                           if count == 1 else f'Break {count} lost links and retain all of their last saved geometry?')
                status = ('Lost link broken. The last saved geometry remains.' if count == 1
                          else f'{count} lost links broken. Their last saved geometry remains.')
            else:
                candidate = remove_lost_projections(graph, sketch_id, identifiers)
                title = 'Remove Lost Projection' if count == 1 else 'Remove Lost Projections'
                message = ('Remove this projection and its last saved geometry from the sketch?' if count == 1
                           else f'Remove these {count} projections and their last saved geometry from the sketch?')
                status = 'Lost projection removed.' if count == 1 else f'{count} lost projections removed.'
            choice = QtWidgets.QMessageBox.question(
                self.window, title, message,
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.Cancel, QtWidgets.QMessageBox.Cancel)
            if choice != QtWidgets.QMessageBox.Yes or not current():
                return False
            manager.record_sketch_constraint_change(candidate)
            manager.history_edit_graph = candidate
            manager.history_selection = None
            manager.render_history_sketch()
            self.report_status(status)
            return True
        except (ValueError, RuntimeError) as exc:
            self.report_status(f'Lost projection unchanged: {exc}')
            return False

    def review_component_origin_placements(self, manager, graph, sketch_id, identifiers, translate):
        from UI.main.component_origin_placement_review import ComponentOriginPlacementReview
        from UI.model.sketch_component_origin import accept_origin_placement_reviews, origin_placement_review_options

        active = manager.active_component_occurrence
        options = origin_placement_review_options(graph, sketch_id, active, identifiers)
        baseline = graph.to_data()
        editor = ComponentOriginPlacementReview(manager, graph, sketch_id, options, self.window,
                                                  translate=translate)
        try:
            approved = self.panel_inputs.exec_dialog(editor) == QtWidgets.QDialog.Accepted
        finally:
            editor.clear_preview()
            editor.deleteLater()
        if not approved:
            return False
        if (self.action_manager is not manager or not manager.sketch_editing
                or manager.history_edit_graph is not graph or manager.history_edit_id != sketch_id
                or manager.active_component_occurrence != active or graph.to_data() != baseline):
            raise ValueError('The selected component origin has changed.')
        candidate = accept_origin_placement_reviews(graph, sketch_id, active, options)
        manager.record_sketch_constraint_change(candidate)
        manager.history_edit_graph = candidate
        manager.history_selection = None
        manager.render_history_sketch()
        self.report_status(translate('Component origin relinked to the reviewed placement.' if len(options) == 1
                                     else 'Component origins relinked to their reviewed placements.'))
        return True

    def manage_sketch_link(self, relink):
        title = 'Relink' if relink else 'Break Link'
        manager = self.action_manager
        try:
            if not manager.sketch_editing or manager.history_edit_id is None:
                raise ValueError('Edit the linked sketch in the scene first.')
            self.disable_active_tool()
            if not relink and (selected := manager.selected_sketch_links()):
                manager.break_sketch_links(selected)
                return
            graph, feature_id = manager.history_edit_graph, manager.history_edit_id
            features = {feature.id: feature for feature in graph.features}
            links = features[feature_id].parameters.get('links', [])
            if not links:
                raise ValueError('This sketch has no geometry links.')
            issues = graph.link_issues.get(feature_id, {})
            translate = getattr(getattr(self, 'shell_language', None), 'text', str)
            if relink and (selected := set(manager.selected_sketch_links())):
                chosen = [link for link in links if link['id'] in selected]
                if len(chosen) == len(selected) and all(link['kind'] == 'component_origin' for link in chosen):
                    if any(link['id'] not in issues for link in chosen):
                        self.report_status(translate('Only unresolved component origin projections can be reviewed.'))
                        return False
                    return self.review_component_origin_placements(manager, graph, feature_id,
                                                                   tuple(link['id'] for link in chosen), translate)
            labels = []
            for i, link in enumerate(links, 1):
                source = features.get(link['source_id'])
                source_name = source.name if source else 'Missing source'
                status = 'Lost · ' if link['id'] in issues else ''
                kind = {'sketch_curve': 'sketch curve'}.get(link['kind'], link['kind'])
                labels.append(f"{i}. {status}{link['operation'].title()} {kind} · {source_name}")
            initial = next((i for i, link in enumerate(links) if link['id'] in issues), 0)
            choice, ok = self.panel_inputs.getItem(self.window, title, 'Sketch link', labels, initial, False)
            if not ok:
                return
            link = links[labels.index(choice)]
            if not relink:
                manager.break_sketch_link(link['id'])
                return
            if link['kind'] == 'component_origin':
                if link['id'] not in issues:
                    self.report_status(translate('Only unresolved component origin projections can be reviewed.'))
                    return False
                return self.review_component_origin_placements(manager, graph, feature_id, (link['id'],), translate)
            if link['operation'] == 'project_surface':
                return self.start_sketch_surface_projection(repair_id=link['id'])
            source_id = manager.preselected_sketch_link_source(link['kind'], single=True)
            if source_id is None:
                source_id = self.choose_sketch_link_source(link['kind'], title)
            if source_id is not None:
                manager.start_sketch_link(link['operation'], link['kind'], source_id, replace_id=link['id'])
        except (ValueError, RuntimeError) as exc:
            QtWidgets.QMessageBox.warning(self.window, title, str(exc))

    def project_sketch_component_origin(self, *, keep_link=True, batch=False, occurrence=None):
        from UI.main.component_origin_batch_dialog import (
            ComponentOriginBatchDialog, occurrence_caption, sketch_coordinates, world_coordinates,
        )
        from UI.main.sketch_origin_preview import SketchOriginPreview, preview_plane
        from UI.model.sketch_component_origin import origin_choices

        tr = getattr(getattr(self, 'shell_language', None), 'text', str)
        manager = self.action_manager
        if not manager.sketch_editing:
            self.report_status(tr('Select a sketch plane first.'))
            return False
        self.disable_active_tool()
        key = manager.history_edit_id
        graph = manager.history_edit_graph if key is not None else manager.parametric_graph
        active = manager.active_component_occurrence

        def selectable():
            options = origin_choices(graph, key, active, detailed=True)
            if occurrence is None:
                return options
            matches = {source: row for source, row in options.items() if row[1] == occurrence}
            return matches if len(matches) == 1 else {}

        choices = selectable()
        if not choices:
            self.report_status(tr('No other component origin is available before this sketch.' if occurrence is None
                                  else 'The selected component origin has changed.'))
            return False
        plane = preview_plane(manager, graph, key)
        labels = {}
        if not batch:
            for i, (source, choice) in enumerate(choices.items(), 1):
                label = f'{i}. {occurrence_caption(choice, tr)} · ({world_coordinates(choice)})'
                if xy := sketch_coordinates(choice, plane):
                    label += ' · ' + tr('Sketch XY ({coordinates})').format(coordinates=xy)
                labels[label] = source

        def current():
            return (self.action_manager is manager and manager.sketch_editing
                    and manager.history_edit_id == key and manager.active_component_occurrence == active
                    and (manager.history_edit_graph if key is not None else manager.parametric_graph) is graph)

        preview = SketchOriginPreview(manager, plane)

        def highlight(source):
            preview.show(choices[source][3] if source is not None and current() else None)

        try:
            if batch:
                dialog = ComponentOriginBatchDialog(choices, self.window, highlight, translate=tr, plane=plane)
                try:
                    accepted = self.panel_inputs.exec_dialog(dialog) == QtWidgets.QDialog.Accepted
                    keys, keep_link = dialog.checked_keys(), dialog.keep_link.isChecked()
                    review_placement = keep_link and dialog.review_placement.isChecked()
                finally:
                    dialog.deleteLater()
            else:
                title = 'Project Component Origin…' if keep_link else 'Project Component Origin as Point…'
                explanation = '' if keep_link else '\n' + tr('The point will not follow the source component.')
                choice, accepted = self.panel_inputs.getItem(
                    self.window, tr(title),
                    tr('Select a component origin (world XYZ and sketch XY in mm).' if plane is not None
                       else 'Select a component origin (world XYZ, mm).') + '\n'
                    + tr('Gold: component origin. Teal: point on the sketch.') + explanation,
                    list(labels), 0, False, on_current=lambda label: highlight(labels.get(label)))
                keys = (labels[choice],) if choice in labels else ()
        finally:
            preview.close()
        if not accepted or not keys:
            return False
        if not current() or selectable() != choices:
            self.report_status(tr('The selected component origin has changed.'))
            return False
        try:
            if batch:
                reviewed = [(source, *choices[source][1:3]) for source in keys]
                return manager.project_sketch_component_origins(reviewed, keep_link=keep_link,
                                                                 review_placement=review_placement)
            source, = keys
            if keep_link:
                return manager.project_sketch_component_origin(source, *choices[source][1:3])
            return manager.project_sketch_component_origin(source, *choices[source][1:3], keep_link=False)
        except (ValueError, RuntimeError) as exc:
            self.report_status(tr(str(exc)))
            return False


    def start_sketch_surface_projection(self, *, intersection=False, repair_id=None, sketch_pair=False, face_pair=False):
        from UI.model.exact_cylinder_rail_section import CYLINDER_RAIL_SECTION
        from UI.model.tracked_generic_cylinder_rails import TRACKED_GENERIC_CYLINDER_RAILS
        from UI.model.tracked_generic_spherical_arcs import TRACKED_GENERIC_SPHERICAL_ARCS
        from UI.model.spherical_seam_normalization import SPHERICAL_SEAM_NORMALIZED_ARCS
        from UI.model.exact_coaxial_round_section import COAXIAL_ROUND_SECTION
        from UI.model.exact_toroidal_round_section import TOROIDAL_ROUND_SECTION
        from UI.model.sketch_conic_sphere_band import CONIC_SPHERE_BAND_CLOSEST, SPHERE_CONIC_RIM_COVERAGE_MODES
        from UI.model.sketch_tilted_ellipse_cone import TILTED_ELLIPSE_CONE_MODES
        from UI.model.sketch_tilted_ellipse_cylinder import TILTED_ELLIPSE_CYLINDER_MODES
        from UI.model.sketch_surface_projection_session import available_projection_curves
        from UI.model.sketch_generic_trimmed_closest import GENERIC_APPROXIMATE_CURVE_CLOSEST
        from UI.model.sketch_conic_cone_rim import CONE_CONIC_RIM_MODES
        from UI.model.sketch_conic_torus_rim import TORUS_CONIC_RIM_MODES
        from UI.model.sketch_conic_sphere_sector import CONIC_SPHERE_SECTOR_CLOSEST
        from UI.model.sketch_central_conic_sphere import CENTRAL_CONIC_SPHERE_CLOSEST
        from UI.model.sketch_central_spline_sphere import CENTRAL_SPLINE_SPHERE_SECTION_MODES
        from UI.model.exact_conic_rail_section import CONIC_RAIL_SECTION
        from UI.model.exact_inclined_torus_section import (
            INCLINED_TORUS_SECTION, INCLINED_TORUS_CROSSING, INCLINED_TORUS_ONE_CONTACT, INCLINED_TORUS_TWO_OPEN_CONTACTS, INCLINED_TORUS_MIXED_CONTACTS, INCLINED_TORUS_MODES,
        )
        from UI.model.exact_torus_meridian_section import TORUS_MERIDIAN_ARCS_SECTION, TORUS_MERIDIAN_SECTION
        from UI.model.exact_torus_axial_section import TORUS_AXIAL_ARCS_SECTION, TORUS_AXIAL_SECTION
        from UI.model.exact_sphere_band_arcs import SPHERE_BAND_ARCS_SECTION
        from UI.model.exact_sphere_pair_section import SPHERE_PAIR_SECTION
        from UI.model.exact_spherical_patch_pair_section import (
            SPHERICAL_PATCH_PAIR_SECTION, is_exact_spherical_pair_patch,
        )
        from UI.model.exact_sphere_sector_arcs import SPHERE_SECTOR_ARCS_SECTION
        from UI.model.exact_sphere_plane_section import SPHERE_PLANE_ARCS_SECTION, SPHERE_PLANE_SECTION
        from UI.model.exact_cylinder_opening_plane_section import (
            CYLINDER_OPENING_PLANE_SECTION, CYLINDER_SECTOR_OPENING_PLANE_SECTION,
        )
        from UI.model.plate_clipped_section_links import PLATE_CLIPPED_SECTOR_SECTION
        from UI.model.cylinder_two_window_section_links import (
            TWO_WINDOW_PLATE_SECTION, TWO_WINDOW_SECTOR_SECTION, TWO_WINDOW_SECTION_MODES, two_window_section_support_role,
        )
        from UI.model.cone_window_section_links import (
            CONE_WINDOW_SECTION, CONE_TWO_WINDOW_SECTION, CONE_WINDOW_LINK_MODES,
            CONE_CLIPPED_WINDOW_SECTION, CONE_CLIPPED_TWO_WINDOW_SECTION, cone_window_support_role,
        )
        from UI.model.sketch_cylindrical_opening_point import cylindrical_opening_support
        from UI.model.exact_cylinder_plane_section import CYLINDER_PLANE_SECTION
        from UI.model.exact_revolution_plane_section import EXACT_REVOLUTION_PLANE_SECTION
        from UI.model.exact_cone_plane_ellipse import CONE_PLANE_ELLIPSE_SECTION
        from UI.model.exact_open_cone_section import OPEN_CONE_SECTION
        from UI.model.exact_cross_cylinder_section import (
            CROSS_CYLINDER_MODES, CROSS_CYLINDER_SECTION, OBLIQUE_CROSS_CYLINDER_SECTION,
        )
        from UI.main.sketch_tool_settings import SketchModifierPanel
        from UI.model.project_to_surface import (
            AFFINE_SPLINE_VECTOR_MODES, ANALYTIC_INTERSECTION_MODES, CIRCULAR_CLOSEST_MODES, CURTAIN_GROUP_MODES, CURTAIN_MODES, EXACT_SKETCH_PAIR_MODES,
            ELLIPTICAL_CYLINDER_CLOSEST, ELLIPTICAL_CYLINDER_COVERAGE, ELLIPTICAL_SECTOR_COVERAGE, EXACT_SPLINE_FACE_PAIR_MODES, EXACT_SPLINE_SECTION_MODES,
            FACE_PAIR_MODES, INTERSECTION_MODES, SECTION_GROUP_MODES, allowed_affine_spline_source,
            LINEAR_CLOSEST_MODES, ECCENTRIC_CONIC_CLOSEST, ECCENTRIC_SPLINE_CLOSEST, PLANAR_CLOSEST, PLANAR_CONIC_CONVEX_CLOSEST, PLANAR_CONIC_REGION_CLOSEST, PLANAR_CONIC_PIERCED_CLOSEST, PLANAR_CONIC_ROUND_MODES, PLANAR_SPLINE_ROUND_MODES, ELLIPTIC_SPLINE_MODES, PLANAR_SPLINE_CONVEX_CLOSEST, PLANAR_SPLINE_REGION_CLOSEST, PLANAR_SPLINE_PIERCED_CLOSEST, SPLINE_CYLINDER_CLOSEST, SPLINE_CYLINDER_RIM_MODES, ROUND_SPLINE_MODES, SKETCH_PAIR_MODES, VECTOR_CYLINDER_MODES, VECTOR_MODES, VECTOR_ROUND_MODES, VECTOR_SPHERE_MODES,
            named_surface_projection_curves,
            named_surface_projection_lines,
        )

        from UI.model.sketch_projection_support import is_independent_surface_support, projection_support_faces
        from UI.model.exact_spline_plane_section import roles_can_pair, section_support_roles
        from UI.model.exact_paired_reversing_sketch_section import REVERSING_SKETCH_MODES
        from UI.model.tracked_two_sketch_sections import TRACKED_TWO_SKETCH_SECTION
        from UI.model.exact_affine_sketch_section import EXACT_STATION_EXTRUDED_MODES
        from UI.model.exact_spline_spline_section import SPLINE_SPLINE_SECTION_MODES

        tr = getattr(getattr(self, 'shell_language', None), 'text', str)
        title = tr('Intersection Curve from Sketches' if sketch_pair else
                   'Intersection Curve from Faces' if face_pair else
                   'Intersection Curve' if intersection else 'Project to Surface')
        self.disable_active_tool()
        manager = self.action_manager
        try:
            if not manager.sketch_editing:
                raise ValueError('Select a sketch plane first.')
            edit_id = manager.history_edit_id
            graph = manager.history_edit_graph if edit_id is not None else manager.parametric_graph
            original = None
            original_mode = None
            projection_types = ('PLANE', 'CYLINDER', 'SPHERE', 'CONE', 'TORUS', 'EXTRUSION', 'BEZIER', 'BSPLINE')
            section_types = (*projection_types, 'REVOLUTION')
            types = section_types if intersection or face_pair else projection_types
            if repair_id is not None:
                from UI.model.sketch_lost_projections import lost_projections

                if not any(row.identifier == repair_id and row.can_relink and row.surface_projection
                           for row in lost_projections(graph, edit_id)):
                    raise ValueError('The surface projection is no longer available to relink.')
                feature = next(step for step in graph.features if step.id == edit_id)
                original = next(link for link in feature.parameters['links'] if link['id'] == repair_id)
                original_mode = original['direction_mode']
                from UI.model.sketch_round_point_recipe import ROUND_POINT_MODES
                from UI.model.sketch_planar_point_projection import PLANAR_POINT_MODES

                from UI.model.sketch_round_vertex_projection import VERTEX_CLOSEST_MODES
                from UI.model.sketch_lost_projections import is_reviewed_point_ray

                if original_mode in VERTEX_CLOSEST_MODES:
                    return self.show_point_surface_projection(tr, repair_id=repair_id, vertex=True)
                if original_mode in (*PLANAR_POINT_MODES, *ROUND_POINT_MODES) or is_reviewed_point_ray(original):
                    return self.show_point_surface_projection(tr, repair_id=repair_id)
                intersection = original_mode in INTERSECTION_MODES
                sketch_pair = original_mode in SKETCH_PAIR_MODES
                face_pair = original_mode in FACE_PAIR_MODES
                title = tr('Relink Surface Projection')
                kind = (original_mode.removeprefix('curtain_').removesuffix('_group').upper()
                        if original_mode in (*CURTAIN_MODES, *CURTAIN_GROUP_MODES)
                        else 'EXTRUSION' if original_mode.endswith('_extrusion')
                        else 'CYLINDER' if original_mode in TILTED_ELLIPSE_CYLINDER_MODES or original_mode == 'closest' or original_mode.endswith('cylinder')
                        or original_mode in VECTOR_CYLINDER_MODES
                        else 'SPHERE' if original_mode.endswith('sphere') or original_mode in VECTOR_SPHERE_MODES
                        else 'CONE' if original_mode in TILTED_ELLIPSE_CONE_MODES or original_mode.endswith('_cone')
                        else 'TORUS' if original_mode.endswith('_torus') else 'PLANE')
                types = (('CYLINDER',) if original_mode in (CYLINDER_RAIL_SECTION, TRACKED_GENERIC_CYLINDER_RAILS, *CROSS_CYLINDER_MODES) else
                         ('SPHERE',) if original_mode in (SPHERE_PAIR_SECTION, SPHERICAL_PATCH_PAIR_SECTION) else
                         ('CYLINDER', 'EXTRUSION') if original_mode == CONIC_RAIL_SECTION else
                         ('CONE', 'PLANE') if original_mode in (OPEN_CONE_SECTION, CONE_PLANE_ELLIPSE_SECTION, *CONE_WINDOW_LINK_MODES) else
                         ('TORUS', 'PLANE') if original_mode in (*INCLINED_TORUS_MODES, TORUS_MERIDIAN_SECTION, TORUS_AXIAL_SECTION, TORUS_AXIAL_ARCS_SECTION, TORUS_MERIDIAN_ARCS_SECTION) else
                         ('SPHERE', 'PLANE') if original_mode in (TRACKED_GENERIC_SPHERICAL_ARCS, SPHERICAL_SEAM_NORMALIZED_ARCS, SPHERE_PLANE_SECTION, SPHERE_PLANE_ARCS_SECTION, SPHERE_SECTOR_ARCS_SECTION, SPHERE_BAND_ARCS_SECTION) else
                         ('CYLINDER', 'PLANE') if original_mode in (CYLINDER_PLANE_SECTION, CYLINDER_OPENING_PLANE_SECTION, CYLINDER_SECTOR_OPENING_PLANE_SECTION, PLATE_CLIPPED_SECTOR_SECTION, *TWO_WINDOW_SECTION_MODES) else
                         ('TORUS', 'CYLINDER', 'CONE', 'SPHERE') if original_mode == TOROIDAL_ROUND_SECTION else
                         ('CYLINDER', 'CONE', 'SPHERE') if original_mode == COAXIAL_ROUND_SECTION else
                         ('BEZIER', 'BSPLINE') if original_mode in SPLINE_SPLINE_SECTION_MODES else section_types if face_pair else ('BEZIER', 'BSPLINE')
                         if original_mode in (*AFFINE_SPLINE_VECTOR_MODES, *EXACT_SPLINE_SECTION_MODES) else (kind,))

            def usable_sources(sketch):
                if original_mode in (*TILTED_ELLIPSE_CONE_MODES, *TILTED_ELLIPSE_CYLINDER_MODES):
                    return available_projection_curves(sketch, original_mode)
                if original_mode in ('normal', 'vector', *LINEAR_CLOSEST_MODES, *ANALYTIC_INTERSECTION_MODES,
                                     *VECTOR_ROUND_MODES, *EXACT_SPLINE_SECTION_MODES):
                    return named_surface_projection_lines(sketch)
                curves = named_surface_projection_curves(sketch)
                if original_mode in AFFINE_SPLINE_VECTOR_MODES:
                    return [(key, edge) for key, edge in curves if allowed_affine_spline_source(original_mode, edge)]
                if original_mode in (ECCENTRIC_SPLINE_CLOSEST, *CENTRAL_SPLINE_SPHERE_SECTION_MODES, *ELLIPTIC_SPLINE_MODES, PLANAR_SPLINE_CONVEX_CLOSEST, PLANAR_SPLINE_REGION_CLOSEST, PLANAR_SPLINE_PIERCED_CLOSEST, *PLANAR_SPLINE_ROUND_MODES, SPLINE_CYLINDER_CLOSEST, *SPLINE_CYLINDER_RIM_MODES, *ROUND_SPLINE_MODES):
                    return [(key, edge) for key, edge in curves if edge.geom_type.name in ('BEZIER', 'BSPLINE')]
                if original_mode in CIRCULAR_CLOSEST_MODES:
                    kinds = (('CIRCLE', 'ELLIPSE') if original_mode in (*TORUS_CONIC_RIM_MODES, *CONE_CONIC_RIM_MODES, *SPHERE_CONIC_RIM_COVERAGE_MODES, CONIC_SPHERE_BAND_CLOSEST, CONIC_SPHERE_SECTOR_CLOSEST, CENTRAL_CONIC_SPHERE_CLOSEST, ECCENTRIC_CONIC_CLOSEST, PLANAR_CONIC_CONVEX_CLOSEST, PLANAR_CONIC_REGION_CLOSEST, PLANAR_CONIC_PIERCED_CLOSEST, *PLANAR_CONIC_ROUND_MODES)
                             else ('ELLIPSE',) if original_mode in (ELLIPTICAL_CYLINDER_CLOSEST, ELLIPTICAL_CYLINDER_COVERAGE, ELLIPTICAL_SECTOR_COVERAGE) else ('CIRCLE',))
                    return [(key, edge) for key, edge in curves if edge.geom_type.name in kinds]
                if original_mode is not None and original_mode not in (*CURTAIN_MODES, *CURTAIN_GROUP_MODES, PLANAR_CLOSEST, *SKETCH_PAIR_MODES):
                    return [(key, edge) for key, edge in curves if edge.geom_type.name != 'LINE']
                return curves

            def current():
                return (self.action_manager is manager and manager.sketch_editing
                        and manager.history_edit_id == edit_id
                        and (manager.history_edit_graph if edit_id is not None else manager.parametric_graph) is graph)

            source_kind = 'projection_face' if face_pair else 'sketch_curve'
            valid_sources = {item.id for item in manager.sketch_link_sources(source_kind)
                             if (any(face.geom_type.name in types for face in projection_support_faces(graph.results[item.id]))
                                 if face_pair else usable_sources(graph.results[item.id]))}
            window_repair_plan = None
            if original_mode in (PLATE_CLIPPED_SECTOR_SECTION, *TWO_WINDOW_SECTION_MODES, *CONE_WINDOW_LINK_MODES):
                from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan

                window_repair_plan = GroupSurfaceRepairPlan(original)
                valid_sources = {key for key in valid_sources
                                 if window_repair_plan.allowed(graph, graph.feature_step(key), target=False)}
            exact_roles = {}
            if original_mode in EXACT_SPLINE_FACE_PAIR_MODES:
                exact_roles = {key: section_support_roles(projection_support_faces(graph.results[key]), original_mode)
                               for key in valid_sources}
                valid_sources = {key for key, roles in exact_roles.items() if any(
                    key != other and roles_can_pair(roles, candidates) for other, candidates in exact_roles.items())}
            if face_pair and len(valid_sources) < (1 if window_repair_plan is not None else 2):
                raise ValueError('Choose two different solid or surface features earlier in the Timeline.')
            if sketch_pair:
                normals = {key: graph.results[key].plane.z_dir for key in valid_sources}
                valid_sources = {key for key, n in normals.items()
                                 if any(n.cross(other).length >= .01 for other in normals.values())}
            if not (intersection or repair_id is not None or sketch_pair or face_pair):
                from UI.main.sketch_point_surface_panel import (
                    DATUM_PICK_ITEM,point_projection_supports,point_sources,numerical_point_projection_supports,
                )

                point_catalog = point_sources(graph, edit_id)
                if point_catalog and (point_projection_supports(graph,edit_id) or numerical_point_projection_supports(graph,edit_id)):
                    if not valid_sources:
                        return self.show_point_surface_projection(tr)
                    point_label = ('Sketch or construction point' if any(
                        names == (DATUM_PICK_ITEM,) for _, names in point_catalog.values()) else 'Named sketch point')
                    entries = (tr('Sketch curves'), tr(point_label))
                    selected, accepted = self.panel_inputs.getItem(
                        self.window, title, tr('Geometry to project'), list(entries), 0, False)
                    if not accepted or selected not in entries or not current():
                        return False
                    if selected == entries[1]:
                        return self.show_point_surface_projection(tr)
            if not valid_sources:
                raise ValueError('Choose two different sketches on nonparallel planes earlier in the Timeline.'
                                 if sketch_pair else 'No earlier sketch has a compatible named source curve.')
            from UI.model.project_to_surface import live_spherical_section_source

            locked = original is not None and live_spherical_section_source(graph, original) is not None
            source_id = (original['source_id'] if locked else
                         self.choose_sketch_link_source(source_kind, title, allowed=valid_sources))
            if locked and source_id not in valid_sources:
                raise ValueError('The original live face is no longer available for spherical section repair.')
            if locked:
                target_ref = original['target_face']
                types = (target_ref.get('local', target_ref)['geometry'],)
            if source_id is None or not current():
                return False
            if sketch_pair:
                first_normal = graph.results[source_id].plane.z_dir
                valid_targets = {key for key in valid_sources - {source_id}
                                 if first_normal.cross(graph.results[key].plane.z_dir).length >= .01}
                if not valid_targets:
                    raise ValueError('No other earlier sketch has a compatible curve on a nonparallel plane.')
                target_id = self.choose_sketch_link_source('sketch_curve', tr('Choose the Second Sketch'),
                                                          allowed=valid_targets)
            else:
                valid_targets = {item.id for item in manager.sketch_link_sources('projection_face')
                                 if item.id != source_id
                                 and any(face.geom_type.name in types for face in projection_support_faces(graph.results[item.id]))}
                if window_repair_plan is not None:
                    valid_targets = {key for key in valid_targets
                                     if window_repair_plan.allowed(graph, graph.feature_step(key), target=True)}
                if exact_roles:
                    valid_targets = {key for key in valid_targets
                                     if roles_can_pair(exact_roles[source_id], exact_roles.get(key, ()))}
                if not valid_targets:
                    raise ValueError('No earlier body has a supported target face.')
                second_title = ('Choose the Second Body' if any(is_independent_surface_support(graph.results[key])
                                                              for key in valid_targets | {source_id})
                                else 'Choose the Second Solid')
                target_id = self.choose_sketch_link_source('projection_face', tr(second_title) if face_pair else title,
                                                          allowed=valid_targets)
            if target_id is None or not current():
                return False

            direction_reference = None
            apply = 'Relink' if original else 'Apply Intersection' if intersection or sketch_pair or face_pair else 'Apply Projection'
            panel = SketchModifierPanel(title, tr(apply), self.stop_sketch_modifier)
            panel.done_button.setText(tr('Done'))
            if face_pair:
                note = QtWidgets.QLabel(tr('Select one face on each body. Only curves on both trimmed faces are kept.'))
                note.setWordWrap(True)
                panel.label_field(tr('Geometry'), note)

                first_types, second_types = (
                    {face.geom_type.name for face in projection_support_faces(graph.results[key])}
                    for key in (source_id, target_id))
                exact_available = ('PLANE' in first_types and bool(second_types.intersection(('BEZIER', 'BSPLINE')))
                                   or 'PLANE' in second_types and bool(first_types.intersection(('BEZIER', 'BSPLINE'))))
                exact = exact_extruded = exact_both = exact_rails = exact_circular = exact_toroidal = exact_cross = exact_oblique = exact_conic = exact_open_cone = exact_inclined_torus = exact_inclined_torus_crossing = exact_inclined_torus_one_contact = exact_inclined_torus_two_open_contacts = exact_inclined_torus_mixed_contacts = exact_sphere_plane = exact_sphere_plane_arcs = normalized_spherical_seams = exact_sphere_sector_arcs = exact_sphere_band_arcs = exact_cylinder_plane = exact_cone_ellipse = exact_torus_meridian = exact_torus_axial = exact_torus_axial_arcs = exact_torus_meridian_arcs = None
                exact_sphere_pair = exact_spherical_patch_pair = exact_cylinder_opening_plane = exact_revolution_plane = None
                exact_cone_window = exact_cone_two_window = None
                clipped_cone_window = clipped_cone_two_window = None
                exact_cylinder_sector_opening_plane = exact_plate_clipped_sector = exact_two_window_sector = exact_two_window_plate = None
                if original is None and exact_available:
                    exact = QtWidgets.QCheckBox(tr('Exact spline and planar face section'))
                    exact.setObjectName('sketchFacePairExactSpline')
                    exact.setToolTip(tr('Keep native spline branches clipped against a finite straight-edged planar cutter.'))
                    panel.form.addRow(exact)
                    exact.toggled.connect(panel.refresh)

                if original is None and 'EXTRUSION' in first_types and 'EXTRUSION' in second_types:
                    exact_extruded = QtWidgets.QCheckBox(tr('Exact intersection of two spline extrusions'))
                    exact_extruded.setObjectName('sketchFacePairExactExtrusions')
                    exact_extruded.setToolTip(tr('Keep every native crossing segment clipped to both finite extrusion faces.'))
                    panel.form.addRow(exact_extruded)
                    if exact is not None:
                        exact_extruded.toggled.connect(lambda active: exact.setEnabled(not active))
                    exact_extruded.toggled.connect(panel.refresh)

                if original is None and first_types.intersection(('BEZIER','BSPLINE')) and second_types.intersection(('BEZIER','BSPLINE')):
                    exact_both = QtWidgets.QCheckBox(tr('Exact intersection of two native spline faces'))
                    exact_both.setObjectName('sketchFacePairExactSplineSpline')
                    exact_both.setToolTip(tr('Keep each native crossing inside the common finite Bézier chart.'))
                    panel.form.addRow(exact_both)
                    for other in (exact,exact_extruded):
                        if other is not None:
                            exact_both.toggled.connect(lambda active, item=other: item.setEnabled(not active))
                    exact_both.toggled.connect(panel.refresh)

                if original is None and 'CYLINDER' in first_types and 'CYLINDER' in second_types:
                    exact_rails = QtWidgets.QCheckBox(tr('Exact rails of parallel cylinders'))
                    exact_rails.setObjectName('sketchFacePairExactCylinderRails')
                    exact_rails.setToolTip(tr('Keep the straight crossing branches clipped to both finite cylindrical faces.'))
                    panel.form.addRow(exact_rails)
                    exact_cross = QtWidgets.QCheckBox(tr('Exact ellipses of perpendicular cylinders'))
                    exact_cross.setObjectName('sketchFacePairExactCrossCylinder')
                    exact_cross.setToolTip(tr('Keep finite elliptical branches from crossing equal-radius cylinders with perpendicular axes.'))
                    panel.form.addRow(exact_cross)
                    exact_oblique = QtWidgets.QCheckBox(tr('Exact ellipses of oblique cylinders'))
                    exact_oblique.setObjectName('sketchFacePairExactObliqueCylinder')
                    exact_oblique.setToolTip(tr('Keep native elliptical arcs of equal-radius cylinders with intersecting axes.'))
                    panel.form.addRow(exact_oblique)
                round_types = {'CYLINDER', 'CONE', 'SPHERE'}
                if (original is None and first_types & round_types and second_types & round_types
                        and (first_types | second_types) & {'CONE', 'SPHERE'}):
                    exact_circular = QtWidgets.QCheckBox(tr('Exact circular sections of round faces'))
                    exact_circular.setObjectName('sketchFacePairExactCoaxialRound')
                    exact_circular.setToolTip(tr('Keep exact circles or arcs where supported round walls cross, regardless of sphere chart orientation.'))
                    panel.form.addRow(exact_circular)

                toroidal_types = round_types | {'TORUS'}
                if (original is None and first_types & toroidal_types and second_types & toroidal_types
                        and 'TORUS' in first_types | second_types):
                    exact_toroidal = QtWidgets.QCheckBox(tr('Exact toroidal sections'))
                    exact_toroidal.setObjectName('sketchFacePairExactToroidalRound')
                    exact_toroidal.setToolTip(tr('Keep circular crossing sections of a ring torus and another coaxial round wall.'))
                    panel.form.addRow(exact_toroidal)

                conic_types = {'CYLINDER', 'EXTRUSION'}
                if (original is None and first_types & conic_types and second_types & conic_types
                        and 'EXTRUSION' in first_types | second_types):
                    exact_conic = QtWidgets.QCheckBox(tr('Exact rails of parallel conic walls'))
                    exact_conic.setObjectName('sketchFacePairExactConicRails')
                    exact_conic.setToolTip(tr('Keep straight intersections of parallel circle and ellipse extrusions.'))
                    panel.form.addRow(exact_conic)

                if (original is None and (('CONE' in first_types and 'PLANE' in second_types)
                        or ('PLANE' in first_types and 'CONE' in second_types))):
                    exact_open_cone = QtWidgets.QCheckBox(tr('Exact open sections of a cone'))
                    exact_open_cone.setObjectName('sketchFacePairExactOpenCone')
                    exact_open_cone.setToolTip(tr('Keep trimmed native parabola or hyperbola arcs of a regular cone and plane.'))
                    panel.form.addRow(exact_open_cone)
                    exact_cone_ellipse = QtWidgets.QCheckBox(tr('Exact elliptical section of a cone'))
                    exact_cone_ellipse.setObjectName('sketchFacePairExactConeEllipse')
                    exact_cone_ellipse.setToolTip(tr('Keep one native ellipse or elliptical arc within the two face trims.'))
                    panel.form.addRow(exact_cone_ellipse)

                if (original is None and (('TORUS' in first_types and 'PLANE' in second_types)
                        or ('PLANE' in first_types and 'TORUS' in second_types))):
                    exact_inclined_torus = QtWidgets.QCheckBox(tr('Exact inclined circles of a torus'))
                    exact_inclined_torus.setObjectName('sketchFacePairExactInclinedTorus')
                    exact_inclined_torus.setToolTip(tr('Keep the circular arcs of a central inclined torus section, outside the shared tangencies.'))
                    panel.form.addRow(exact_inclined_torus)
                    exact_inclined_torus_crossing = QtWidgets.QCheckBox(tr('Two complete crossing circles of a torus'))
                    exact_inclined_torus_crossing.setObjectName('sketchFacePairExactInclinedTorusCrossing')
                    exact_inclined_torus_crossing.setToolTip(tr('Keep two separate closed circles through both shared torus contacts.'))
                    panel.form.addRow(exact_inclined_torus_crossing)
                    exact_inclined_torus_one_contact = QtWidgets.QCheckBox(tr('Two torus arcs with one crossing'))
                    exact_inclined_torus_one_contact.setObjectName('sketchFacePairExactInclinedTorusOneContact')
                    exact_inclined_torus_one_contact.setToolTip(tr('Keep two separate open arcs through one shared interior contact.'))
                    panel.form.addRow(exact_inclined_torus_one_contact)
                    exact_inclined_torus_two_open_contacts = QtWidgets.QCheckBox(tr('Two open torus arcs with two crossings'))
                    exact_inclined_torus_two_open_contacts.setObjectName('sketchFacePairExactInclinedTorusTwoOpenContacts')
                    exact_inclined_torus_two_open_contacts.setToolTip(
                        tr('Keep two separate open arcs through both shared interior contacts.'))
                    panel.form.addRow(exact_inclined_torus_two_open_contacts)
                    exact_inclined_torus_mixed_contacts = QtWidgets.QCheckBox(tr('Torus circle and arc with two crossings'))
                    exact_inclined_torus_mixed_contacts.setObjectName('sketchFacePairExactInclinedTorusMixedContacts')
                    exact_inclined_torus_mixed_contacts.setToolTip(
                        tr('Keep one complete circle and one open arc through both shared crossings.'))
                    panel.form.addRow(exact_inclined_torus_mixed_contacts)
                    exact_torus_meridian = QtWidgets.QCheckBox(tr('Exact meridian section of a torus'))
                    exact_torus_meridian.setObjectName('sketchFacePairExactTorusMeridian')
                    exact_torus_meridian.setToolTip(tr('Keep the exact tube circles or arcs where the plane contains the torus axis.'))
                    panel.form.addRow(exact_torus_meridian)
                    exact_torus_axial = QtWidgets.QCheckBox(tr('Exact transverse section of a torus'))
                    exact_torus_axial.setObjectName('sketchFacePairExactTorusAxial')
                    exact_torus_axial.setToolTip(tr('Keep the inner and outer circles or arcs perpendicular to the torus axis.'))
                    panel.form.addRow(exact_torus_axial)
                    exact_torus_axial_arcs = QtWidgets.QCheckBox(tr('Exact split transverse arcs of a torus'))
                    exact_torus_axial_arcs.setObjectName('sketchFacePairExactTorusAxialArcs')
                    exact_torus_axial_arcs.setToolTip(tr('Keep separate native arcs when the plate splits an inner or outer circle.'))
                    panel.form.addRow(exact_torus_axial_arcs)
                    exact_torus_meridian_arcs = QtWidgets.QCheckBox(tr('Exact split meridian arcs of a torus'))
                    exact_torus_meridian_arcs.setObjectName('sketchFacePairExactTorusMeridianArcs')
                    exact_torus_meridian_arcs.setToolTip(tr('Keep separate native arcs on either signed tube circle in the meridian plane.'))
                    panel.form.addRow(exact_torus_meridian_arcs)

                if original is None and 'SPHERE' in first_types and 'SPHERE' in second_types:
                    exact_sphere_pair = QtWidgets.QCheckBox(tr('Exact intersection of two spherical faces'))
                    exact_sphere_pair.setObjectName('sketchFacePairExactSpherePair')
                    exact_sphere_pair.setToolTip(tr('Keep the native circle or arcs inside both spherical faces.'))
                    panel.form.addRow(exact_sphere_pair)
                    if any(is_exact_spherical_pair_patch(face)
                           for key in (source_id, target_id) for face in projection_support_faces(graph.results[key])):
                        exact_spherical_patch_pair = QtWidgets.QCheckBox(tr('Exact intersection of trimmed spherical faces'))
                        exact_spherical_patch_pair.setObjectName('sketchFacePairExactSphericalPatchPair')
                        exact_spherical_patch_pair.setToolTip(
                            tr('Keep native arcs within both spherical faces, including meridian and latitude trims.'))
                        panel.form.addRow(exact_spherical_patch_pair)

                if (original is None and (('SPHERE' in first_types and 'PLANE' in second_types)
                        or ('PLANE' in first_types and 'SPHERE' in second_types))):
                    exact_sphere_plane = QtWidgets.QCheckBox(tr('Exact circular section of a sphere'))
                    exact_sphere_plane.setObjectName('sketchFacePairExactSpherePlane')
                    exact_sphere_plane.setToolTip(tr('Keep one native circle or arc within both face boundaries.'))
                    panel.form.addRow(exact_sphere_plane)
                    exact_sphere_plane_arcs = QtWidgets.QCheckBox(tr('Exact split arcs of a sphere'))
                    exact_sphere_plane_arcs.setObjectName('sketchFacePairExactSpherePlaneArcs')
                    exact_sphere_plane_arcs.setToolTip(tr('Keep two to four exact circular arcs cut by the planar face.'))
                    panel.form.addRow(exact_sphere_plane_arcs)
                    normalized_spherical_seams = QtWidgets.QCheckBox(tr('Join verified spherical seams'))
                    normalized_spherical_seams.setObjectName('sketchFacePairNormalizeSphericalSeams')
                    normalized_spherical_seams.setToolTip(tr('Keep each circular arc continuous across a sphere seam, but not across a real opening.'))
                    panel.form.addRow(normalized_spherical_seams)
                    exact_sphere_sector_arcs = QtWidgets.QCheckBox(tr('Exact split arcs of a spherical sector'))
                    exact_sphere_sector_arcs.setObjectName('sketchFacePairExactSphereSectorArcs')
                    exact_sphere_sector_arcs.setToolTip(tr('Keep separate native arcs ending at the plate or a spherical meridian.'))
                    panel.form.addRow(exact_sphere_sector_arcs)
                    exact_sphere_band_arcs = QtWidgets.QCheckBox(tr('Exact split arcs of a spherical band'))
                    exact_sphere_band_arcs.setObjectName('sketchFacePairExactSphereBandArcs')
                    exact_sphere_band_arcs.setToolTip(tr('Keep separate native arcs ending at the plate or a latitude boundary.'))
                    panel.form.addRow(exact_sphere_band_arcs)

                if (original is None and
                        (('REVOLUTION' in first_types and 'PLANE' in second_types)
                         or ('PLANE' in first_types and 'REVOLUTION' in second_types))
                        and all(graph.body_names.get(key) and graph.results[key].solids()
                                for key in (source_id, target_id))):
                    exact_revolution_plane = QtWidgets.QCheckBox(tr('Exact circular section of a revolution'))
                    exact_revolution_plane.setObjectName('sketchFacePairExactRevolutionPlane')
                    exact_revolution_plane.setToolTip(tr('Keep native circles or arcs at a unique axis-normal section, clipped to both original faces.'))
                    panel.form.addRow(exact_revolution_plane)

                if (original is None and (('CYLINDER' in first_types and 'PLANE' in second_types)
                        or ('PLANE' in first_types and 'CYLINDER' in second_types))):
                    exact_cylinder_plane = QtWidgets.QCheckBox(tr('Exact inclined section of a cylinder'))
                    exact_cylinder_plane.setObjectName('sketchFacePairExactCylinderPlane')
                    exact_cylinder_plane.setToolTip(tr('Keep one native ellipse or elliptical arc within the two face trims.'))
                    panel.form.addRow(exact_cylinder_plane)
                    window_types = set()
                    sector_with_solid_plate = False
                    two_window_pair_available = two_window_solid_plate = False
                    for key, other_id, other in ((source_id, target_id, second_types),
                                                 (target_id, source_id, first_types)):
                        if 'PLANE' not in other:
                            continue
                        for candidate in projection_support_faces(graph.results[key]):
                            if candidate.geom_type.name != 'CYLINDER':
                                continue
                            if len(candidate.inner_wires()) == 2:
                                if (two_window_section_support_role(candidate, named_solid=bool(graph.body_names.get(key))) == 'sector'
                                        and any(two_window_section_support_role(face, named_solid=False) == 'plate'
                                                for face in projection_support_faces(graph.results[other_id]))):
                                    two_window_pair_available = True
                                    two_window_solid_plate |= bool(graph.body_names.get(other_id))
                                continue
                            if len(candidate.inner_wires()) != 1:
                                continue
                            try:
                                _, _, _, full, _ = cylindrical_opening_support(candidate)
                            except ValueError:
                                continue
                            window_types.add(full)
                            if not full and graph.body_names.get(other_id):
                                sector_with_solid_plate = True
                    if True in window_types:
                        exact_cylinder_opening_plane = QtWidgets.QCheckBox(tr('Exact split ellipse at a cylindrical window'))
                        exact_cylinder_opening_plane.setObjectName('sketchFacePairExactCylinderOpeningPlane')
                        exact_cylinder_opening_plane.setToolTip(tr(
                            'Keep the two native ellipse arcs on a full cylindrical band with one rectangular window.'))
                        panel.form.addRow(exact_cylinder_opening_plane)
                    if False in window_types:
                        exact_cylinder_sector_opening_plane = QtWidgets.QCheckBox(
                            tr('Three exact arcs inside the plate'))
                        exact_cylinder_sector_opening_plane.setAccessibleName(
                            tr('Exact three-arc section at a cylindrical sector window'))
                        exact_cylinder_sector_opening_plane.setObjectName('sketchFacePairExactCylinderSectorOpeningPlane')
                        exact_cylinder_sector_opening_plane.setToolTip(tr(
                            'Keep the three separate native ellipse arcs between the sector sides and window rims.'))
                        panel.form.addRow(exact_cylinder_sector_opening_plane)
                    if sector_with_solid_plate:
                        exact_plate_clipped_sector = QtWidgets.QCheckBox(
                            tr('Three exact arcs to the plate edges'))
                        exact_plate_clipped_sector.setAccessibleName(tr('Three exact arcs clipped by a plate edge'))
                        exact_plate_clipped_sector.setObjectName('sketchFacePairPlateClippedSector')
                        exact_plate_clipped_sector.setToolTip(tr(
                            'Keep three exact ellipse arcs and attach the cut ends to straight edges of the solid plate.'))
                        panel.form.addRow(exact_plate_clipped_sector)
                    if two_window_pair_available:
                        exact_two_window_sector = QtWidgets.QCheckBox(tr('Exact section across two cylinder windows'))
                        exact_two_window_sector.setObjectName('sketchFacePairExactTwoWindowSector')
                        exact_two_window_sector.setToolTip(tr(
                            'Keep three directed ellipse arcs on their original sector and window edges.'))
                        panel.form.addRow(exact_two_window_sector)
                    if two_window_solid_plate:
                        exact_two_window_plate = QtWidgets.QCheckBox(tr('Two-window section trimmed by plate edges'))
                        exact_two_window_plate.setObjectName('sketchFacePairExactTwoWindowPlate')
                        exact_two_window_plate.setToolTip(tr(
                            'Trim only the outer arc ends to the actual edges of a solid plate; keep all four window contacts.'))
                        panel.form.addRow(exact_two_window_plate)




                if original is None:
                    def cone_window_choice(mode, object_name, label, tooltip):
                        for cone_id,plate_id in ((source_id,target_id),(target_id,source_id)):
                            if not graph.body_names.get(cone_id):
                                continue
                            cone_faces = projection_support_faces(graph.results[cone_id])
                            if not any(cone_window_support_role(face,named_solid=True,mode=mode) == 'sector'
                                       for face in cone_faces):
                                continue
                            plate_faces = projection_support_faces(graph.results[plate_id])
                            named_plate = bool(graph.body_names.get(plate_id))
                            if not any(cone_window_support_role(face,named_solid=named_plate,mode=mode) == 'plate'
                                       for face in plate_faces):
                                continue
                            choice = QtWidgets.QCheckBox(tr(label))
                            choice.setObjectName(object_name)
                            choice.setToolTip(tr(tooltip))
                            panel.form.addRow(choice)
                            return choice
                        return None

                    exact_cone_window = cone_window_choice(
                        CONE_WINDOW_SECTION, 'sketchFacePairExactConeWindow',
                        'Exact cone section across one window',
                        'Keep two exact ellipse arcs on their original cone and window edges.')
                    exact_cone_two_window = cone_window_choice(
                        CONE_TWO_WINDOW_SECTION, 'sketchFacePairExactConeTwoWindow',
                        'Exact cone section across two windows',
                        'Keep three exact ellipse arcs between two separate openings in the cone.')
                    clipped_cone_window = cone_window_choice(
                        CONE_CLIPPED_WINDOW_SECTION, 'sketchFacePairClippedConeWindow',
                        'Cone with one window: trim at plate edges',
                        'Trim only the outer ends of the two ellipse arcs and preserve both window contacts.')
                    clipped_cone_two_window = cone_window_choice(
                        CONE_CLIPPED_TWO_WINDOW_SECTION, 'sketchFacePairClippedConeTwoWindow',
                        'Cone with two windows: trim at plate edges',
                        'Trim only the outer ends of the three ellipse arcs and preserve all four window contacts.')


                analytic = tuple(item for item in (exact_rails, exact_circular, exact_toroidal, exact_cross, exact_oblique, exact_conic, exact_open_cone, exact_inclined_torus, exact_inclined_torus_crossing, exact_inclined_torus_one_contact, exact_inclined_torus_two_open_contacts, exact_inclined_torus_mixed_contacts, exact_sphere_plane, exact_sphere_plane_arcs, normalized_spherical_seams, exact_sphere_sector_arcs, exact_sphere_band_arcs, exact_cylinder_plane, exact_cylinder_opening_plane, exact_cylinder_sector_opening_plane, exact_plate_clipped_sector, exact_two_window_sector, exact_two_window_plate, exact_cone_window, exact_cone_two_window, clipped_cone_window, clipped_cone_two_window, exact_cone_ellipse, exact_torus_meridian, exact_torus_axial, exact_torus_axial_arcs, exact_torus_meridian_arcs, exact_sphere_pair, exact_spherical_patch_pair, exact_revolution_plane)
                                 if item is not None)
                prior = tuple(item for item in (exact, exact_extruded, exact_both) if item is not None)

                def sync_round_choices(*_, changed_analytic=False):
                    for choice in analytic:
                        choice.setEnabled(choice.isChecked() or not any(
                            other is not choice and other.isChecked() for other in (*analytic, *prior)))
                    if changed_analytic:
                        for item in prior:
                            item.setEnabled(not any(choice.isChecked() for choice in analytic))

                for item in analytic:
                    item.toggled.connect(lambda _on: sync_round_choices(changed_analytic=True))
                    item.toggled.connect(panel.refresh)
                for item in prior:
                    item.toggled.connect(sync_round_choices)

                def settings():
                    if (original_mode == SPHERICAL_PATCH_PAIR_SECTION
                            or exact_spherical_patch_pair is not None and exact_spherical_patch_pair.isChecked()):
                        return SPHERICAL_PATCH_PAIR_SECTION, None
                    if original_mode == SPHERE_PAIR_SECTION or exact_sphere_pair is not None and exact_sphere_pair.isChecked():
                        return SPHERE_PAIR_SECTION, None
                    if original_mode == CYLINDER_RAIL_SECTION or exact_rails is not None and exact_rails.isChecked():
                        return CYLINDER_RAIL_SECTION, None
                    if original_mode == COAXIAL_ROUND_SECTION or exact_circular is not None and exact_circular.isChecked():
                        return COAXIAL_ROUND_SECTION, None
                    if original_mode == TOROIDAL_ROUND_SECTION or exact_toroidal is not None and exact_toroidal.isChecked():
                        return TOROIDAL_ROUND_SECTION, None
                    if original_mode == CROSS_CYLINDER_SECTION or exact_cross is not None and exact_cross.isChecked():
                        return CROSS_CYLINDER_SECTION, None
                    if (original_mode == OBLIQUE_CROSS_CYLINDER_SECTION
                            or exact_oblique is not None and exact_oblique.isChecked()):
                        return OBLIQUE_CROSS_CYLINDER_SECTION, None
                    if original_mode == CONIC_RAIL_SECTION or exact_conic is not None and exact_conic.isChecked():
                        return CONIC_RAIL_SECTION, None
                    if (original_mode == OPEN_CONE_SECTION
                            or exact_open_cone is not None and exact_open_cone.isChecked()):
                        return OPEN_CONE_SECTION, None
                    if (original_mode == INCLINED_TORUS_SECTION
                            or exact_inclined_torus is not None and exact_inclined_torus.isChecked()):
                        return INCLINED_TORUS_SECTION, None
                    if (original_mode == INCLINED_TORUS_CROSSING
                            or exact_inclined_torus_crossing is not None and exact_inclined_torus_crossing.isChecked()):
                        return INCLINED_TORUS_CROSSING, None
                    if (original_mode == INCLINED_TORUS_ONE_CONTACT
                            or exact_inclined_torus_one_contact is not None and exact_inclined_torus_one_contact.isChecked()):
                        return INCLINED_TORUS_ONE_CONTACT, None
                    if (original_mode == INCLINED_TORUS_TWO_OPEN_CONTACTS
                            or exact_inclined_torus_two_open_contacts is not None
                            and exact_inclined_torus_two_open_contacts.isChecked()):
                        return INCLINED_TORUS_TWO_OPEN_CONTACTS, None
                    if (original_mode == INCLINED_TORUS_MIXED_CONTACTS
                            or exact_inclined_torus_mixed_contacts is not None
                            and exact_inclined_torus_mixed_contacts.isChecked()):
                        return INCLINED_TORUS_MIXED_CONTACTS, None
                    if (original_mode == SPHERE_PLANE_SECTION
                            or exact_sphere_plane is not None and exact_sphere_plane.isChecked()):
                        return SPHERE_PLANE_SECTION, None
                    if (original_mode == SPHERE_PLANE_ARCS_SECTION
                            or exact_sphere_plane_arcs is not None and exact_sphere_plane_arcs.isChecked()):
                        return SPHERE_PLANE_ARCS_SECTION, None
                    if (original_mode == SPHERICAL_SEAM_NORMALIZED_ARCS
                            or normalized_spherical_seams is not None and normalized_spherical_seams.isChecked()):
                        return SPHERICAL_SEAM_NORMALIZED_ARCS, None
                    if (original_mode == SPHERE_SECTOR_ARCS_SECTION
                            or exact_sphere_sector_arcs is not None and exact_sphere_sector_arcs.isChecked()):
                        return SPHERE_SECTOR_ARCS_SECTION, None
                    if (original_mode == SPHERE_BAND_ARCS_SECTION
                            or exact_sphere_band_arcs is not None and exact_sphere_band_arcs.isChecked()):
                        return SPHERE_BAND_ARCS_SECTION, None
                    if (original_mode == CYLINDER_OPENING_PLANE_SECTION
                            or exact_cylinder_opening_plane is not None and exact_cylinder_opening_plane.isChecked()):
                        return CYLINDER_OPENING_PLANE_SECTION, None
                    if (original_mode == TWO_WINDOW_PLATE_SECTION
                            or exact_two_window_plate is not None and exact_two_window_plate.isChecked()):
                        return TWO_WINDOW_PLATE_SECTION, None
                    if (original_mode == TWO_WINDOW_SECTOR_SECTION
                            or exact_two_window_sector is not None and exact_two_window_sector.isChecked()):
                        return TWO_WINDOW_SECTOR_SECTION, None
                    if (original_mode == PLATE_CLIPPED_SECTOR_SECTION
                            or exact_plate_clipped_sector is not None and exact_plate_clipped_sector.isChecked()):
                        return PLATE_CLIPPED_SECTOR_SECTION, None
                    if (original_mode == CYLINDER_SECTOR_OPENING_PLANE_SECTION
                            or exact_cylinder_sector_opening_plane is not None and exact_cylinder_sector_opening_plane.isChecked()):
                        return CYLINDER_SECTOR_OPENING_PLANE_SECTION, None
                    if (original_mode == EXACT_REVOLUTION_PLANE_SECTION
                            or exact_revolution_plane is not None and exact_revolution_plane.isChecked()):
                        return EXACT_REVOLUTION_PLANE_SECTION, None
                    if (original_mode == CYLINDER_PLANE_SECTION
                            or exact_cylinder_plane is not None and exact_cylinder_plane.isChecked()):
                        return CYLINDER_PLANE_SECTION, None
                    if (original_mode == CONE_CLIPPED_WINDOW_SECTION
                            or clipped_cone_window is not None and clipped_cone_window.isChecked()):
                        return CONE_CLIPPED_WINDOW_SECTION, None
                    if (original_mode == CONE_CLIPPED_TWO_WINDOW_SECTION
                            or clipped_cone_two_window is not None and clipped_cone_two_window.isChecked()):
                        return CONE_CLIPPED_TWO_WINDOW_SECTION, None
                    if (original_mode == CONE_WINDOW_SECTION
                            or exact_cone_window is not None and exact_cone_window.isChecked()):
                        return CONE_WINDOW_SECTION, None
                    if (original_mode == CONE_TWO_WINDOW_SECTION
                            or exact_cone_two_window is not None and exact_cone_two_window.isChecked()):
                        return CONE_TWO_WINDOW_SECTION, None
                    if (original_mode == CONE_PLANE_ELLIPSE_SECTION
                            or exact_cone_ellipse is not None and exact_cone_ellipse.isChecked()):
                        return CONE_PLANE_ELLIPSE_SECTION, None
                    if (original_mode == TORUS_MERIDIAN_SECTION
                            or exact_torus_meridian is not None and exact_torus_meridian.isChecked()):
                        return TORUS_MERIDIAN_SECTION, None
                    if (original_mode == TORUS_AXIAL_SECTION
                            or exact_torus_axial is not None and exact_torus_axial.isChecked()):
                        return TORUS_AXIAL_SECTION, None
                    if (original_mode == TORUS_AXIAL_ARCS_SECTION
                            or exact_torus_axial_arcs is not None and exact_torus_axial_arcs.isChecked()):
                        return TORUS_AXIAL_ARCS_SECTION, None
                    if (original_mode == TORUS_MERIDIAN_ARCS_SECTION
                            or exact_torus_meridian_arcs is not None and exact_torus_meridian_arcs.isChecked()):
                        return TORUS_MERIDIAN_ARCS_SECTION, None
                    if original_mode in SPLINE_SPLINE_SECTION_MODES or exact_both is not None and exact_both.isChecked():
                        return 'intersection_exact_spline_spline', None
                    if (original_mode in EXACT_STATION_EXTRUDED_MODES
                            or exact_extruded is not None and exact_extruded.isChecked()):
                        return 'intersection_exact_extruded_pair', None
                    enabled = original_mode in EXACT_SPLINE_FACE_PAIR_MODES or exact is not None and exact.isChecked()
                    return ('intersection_exact_spline_pair' if enabled else 'intersection_group'), None
            elif sketch_pair:
                note = QtWidgets.QLabel(tr('Select one curve in each sketch. The result follows both sketches.'))
                note.setWordWrap(True)
                panel.label_field(tr('Geometry'), note)

                if original is None:
                    all_segments = QtWidgets.QCheckBox(tr('Keep all intersection curves'))
                    all_segments.setObjectName('sketchIntersectionAllCurves')
                    all_segments.setToolTip(tr('Keep disconnected curves and pieces separated by a seam as one linked group.'))
                    panel.form.addRow(all_segments)
                    all_segments.toggled.connect(panel.refresh)
                    exact = QtWidgets.QCheckBox(tr('Exact sketch intersection'))
                    exact.setObjectName('sketchIntersectionExactAffine')
                    exact.setToolTip(tr('Use matching monotone stations, or intersect a straight curve with a spline, circle or ellipse in another sketch.')
                                     + '\n' + tr('For a reversing spline, pick it first, then choose a finite guide with linear or verified projective station.'))
                    panel.form.addRow(exact)
                    exact.toggled.connect(lambda active: all_segments.setEnabled(not active))
                    exact.toggled.connect(panel.refresh)
                    tracked = QtWidgets.QCheckBox(tr('Track authored sketch boundaries'))
                    tracked.setObjectName('sketchIntersectionTrackSketchBoundaries')
                    tracked.setToolTip(tr('Keep each fitted branch tied to two identifiable source endpoints. This is not an exact analytic section.'))
                    tracked.setEnabled(False)
                    panel.form.addRow(tracked)

                    def update_tracking():
                        tracked.setEnabled(all_segments.isChecked() and not exact.isChecked())

                    all_segments.toggled.connect(update_tracking)
                    exact.toggled.connect(update_tracking)
                    tracked.toggled.connect(panel.refresh)
                elif original_mode in (TRACKED_TWO_SKETCH_SECTION, *REVERSING_SKETCH_MODES):
                    note = QtWidgets.QLabel(tr('The replacement must retain the same directed finite guide crossings.'
                                              if original_mode in REVERSING_SKETCH_MODES
                                              else 'The replacement must retain the same authored sketch boundaries.'))
                    note.setWordWrap(True)
                    panel.form.addRow(note)

                def settings():
                    if original is None:
                        if exact.isChecked():
                            return 'intersection_exact_affine_sketch', None
                        if all_segments.isChecked():
                            return ('intersection_tracked_sketch' if tracked.isChecked() else 'intersection_group'), None
                        return 'intersection_sketches', None
                    if original_mode in EXACT_SKETCH_PAIR_MODES:
                        return 'intersection_exact_affine_sketch', None
                    if original_mode == TRACKED_TWO_SKETCH_SECTION:
                        return 'intersection_tracked_sketch', None
                    return 'intersection_group' if original_mode in SECTION_GROUP_MODES else 'intersection_sketches', None
            elif original:
                fixed_mode = ('intersection_exact_spline' if original_mode in EXACT_SPLINE_SECTION_MODES
                              else 'intersection_group' if original_mode in CURTAIN_GROUP_MODES
                              else 'intersection_curtain' if original_mode in CURTAIN_MODES
                              else 'intersection' if intersection else 'closest' if original_mode.startswith('closest')
                              else 'vector' if original_mode in VECTOR_MODES else 'normal')
                direction = tuple(original['vector']) if fixed_mode == 'vector' else None
                panel.label_field(tr('Geometry'), QtWidgets.QLabel(
                    tr('Choose a replacement curve and face. The original projection mode is kept.')))

                def settings():
                    return fixed_mode, direction
            elif intersection:
                mode_picker = QtWidgets.QComboBox()
                mode_picker.setObjectName('sketchIntersectionMode')
                mode_picker.addItem(tr('Automatic (prefer analytic section)'), 'intersection')
                mode_picker.addItem(tr('Intersect the trimmed face'), 'intersection_curtain')
                mode_picker.addItem(tr('Keep all intersection curves'), 'intersection_group')
                if any(face.geom_type.name in ('BEZIER', 'BSPLINE')
                       for face in projection_support_faces(graph.results[target_id])):
                    mode_picker.addItem(tr('Exact native spline section'), 'intersection_exact_spline')
                mode_picker.setToolTip(tr('Use the trimmed-face mode for partial faces or clipped sections.'))
                panel.label_field(tr('Geometry'), mode_picker)
                mode_picker.currentIndexChanged.connect(panel.refresh)

                def settings():
                    return mode_picker.currentData(), None
            else:
                keep_projection = None
                combo = QtWidgets.QComboBox()
                for label, mode in (('Face Normal', 'normal'), ('Along Vector', 'vector'),
                                    ('Closest Point', 'closest')):
                    combo.addItem(tr(label), mode)
                from UI.model.sketch_projection_support import is_independent_surface_support
                if (is_independent_surface_support(graph.results[target_id]) or
                        graph.body_names.get(target_id) and graph.results[target_id].solids()):
                    combo.addItem(tr('Closest Point (approximate curve)'), GENERIC_APPROXIMATE_CURVE_CLOSEST)
                if any(face.geom_type.name == 'TORUS' for face in projection_support_faces(graph.results[target_id])):
                    combo.setCurrentIndex(combo.findData('closest'))
                combo.setObjectName('sketchSurfaceProjectionDirection')
                combo.setToolTip(tr('For a toroidal face, choose Closest Point.'))
                panel.label_field(tr('Direction'), combo)
                from UI.main.sketch_projection_vector_source import SketchProjectionVectorSource
                from UI.model.sketch_projection_direction import construction_projection_directions

                vector_source = SketchProjectionVectorSource(construction_projection_directions(graph, edit_id),
                    lambda: manager.history_edit_graph if manager.history_edit_id is not None else manager.parametric_graph, tr)
                panel.form.addRow(vector_source)
                vector_arrow = QtWidgets.QCheckBox(tr('Show World Direction Arrow'))
                vector_arrow.setObjectName('sketchProjectionShowVectorArrow')
                vector_arrow.setToolTip(tr('Show the actual projection direction at the selected source curve.'))
                panel.form.addRow(vector_arrow)
                vector_arrow.toggled.connect(lambda enabled: panel.session.set_vector_arrow(enabled)
                                              if panel.session is not None else None)
                direction_reference = vector_source.reference

                fields = tuple(panel.number(tr(f'World {axis}'), value, -1000000., 1000000., decimals=12)
                               for axis, value in zip('XYZ', (0., 0., -1.)))

                approximate_tolerance = panel.number(tr('Approximation tolerance'), .01, .0001, .05,
                                                       suffix=' '+tr('mm'), decimals=4)
                approximate_tolerance.setObjectName('sketchApproximateClosestTolerance')
                approximate_note = QtWidgets.QLabel(tr(
                    'Approximate linked reference only. The error is measured at reviewed stations; not an exact profile or Pipe path.'))
                approximate_note.setObjectName('sketchApproximateClosestNote')
                approximate_note.setWordWrap(True)
                panel.form.addRow(approximate_note)

                guides = QtWidgets.QCheckBox(tr('Show closest endpoint guides'))
                guides.setObjectName('sketchClosestEndpointGuides')
                guides.setToolTip(tr('Show the correspondence of source and projected endpoints on regular round faces.'))
                panel.form.addRow(guides)
                guides.toggled.connect(lambda enabled: panel.session.set_closest_guides(enabled)
                                       if panel.session is not None else None)

                def mode_changed():
                    approximate = combo.currentData() == GENERIC_APPROXIMATE_CURVE_CLOSEST
                    if keep_projection is not None:
                        if approximate:
                            keep_projection.setChecked(True)
                            if panel.session is not None:
                                panel.session.set_projection_link(True)
                        keep_projection.setEnabled(not approximate)
                    approximate_tolerance.setEnabled(approximate)
                    panel.form.setRowVisible(approximate_tolerance, approximate)
                    panel.form.setRowVisible(approximate_note, approximate)
                    along_vector = combo.currentData() == 'vector'
                    if not along_vector and panel.session is not None:
                        panel.session.cancel_model_direction_pick()
                    panel.form.setRowVisible(vector_source, along_vector)
                    panel.form.setRowVisible(vector_arrow, along_vector)
                    manual = along_vector and vector_source.reference() is None
                    for field in fields:
                        field.setEnabled(manual)
                        panel.form.setRowVisible(field, manual)
                    guides.setEnabled(combo.currentData() == 'closest')
                    panel.form.setRowVisible(guides, combo.currentData() == 'closest')
                    panel.refresh()

                combo.currentIndexChanged.connect(mode_changed)
                vector_source.changed.connect(mode_changed)

                def copy_world_xyz(values):
                    for field, value in zip(fields, values, strict=True):
                        with QtCore.QSignalBlocker(field):
                            field.setValue(value)
                    vector_source.feature.setCurrentIndex(0)
                    mode_changed()

                vector_source.use_xyz.connect(copy_world_xyz)

                def pick_model_direction(identifier, kind):
                    if panel.session is not None and panel.session.start_model_direction_pick(
                            identifier, kind, vector_source.accept_model_pick, vector_source.set_pick_active):
                        self.plotter.setFocus()

                vector_source.pick_requested.connect(pick_model_direction)
                vector_source.pick_cancelled.connect(lambda: panel.session.cancel_model_direction_pick()
                                                     if panel.session is not None else None)
                mode_changed()

                def settings():
                    mode = combo.currentData()
                    if mode == GENERIC_APPROXIMATE_CURVE_CLOSEST:
                        return mode, approximate_tolerance.value()
                    return mode, tuple(field.value() for field in fields) if mode == 'vector' else None

            target_catalog, target_picker = {}, None
            if original is None and not (intersection or sketch_pair or face_pair):
                target_catalog = {step.id: step.name for step in manager.sketch_link_sources('projection_face')
                                  if step.id in valid_targets}
            if original is None and not sketch_pair and not face_pair:
                multiple = QtWidgets.QCheckBox(tr('Select multiple target faces'))
                multiple.setObjectName('sketchProjectionMultipleFaces')
                multiple.setToolTip(tr('Choose faces on any eligible target feature. Apply saves all curves together.')
                                    if len(target_catalog) > 1 else
                                    tr('Click faces on the same target to add or remove them. Apply saves all curves together.'))
                panel.form.addRow(multiple)
                multiple.toggled.connect(lambda enabled: panel.session.set_multiple_faces(enabled)
                                         if panel.session is not None else None)
                if len(target_catalog) > 1:
                    from UI.main.sketch_projection_targets import SketchProjectionTargets
                    target_picker = SketchProjectionTargets(target_catalog, target_id, tr, getattr(self.plotter, 'setFocus', None))
                    panel.form.addRow(target_picker)
                    panel.form.setRowVisible(target_picker, False)
                    multiple.toggled.connect(lambda enabled: panel.form.setRowVisible(target_picker, enabled))
            if original is None and not (intersection or sketch_pair or face_pair):
                multiple_sources = QtWidgets.QCheckBox(tr('Select multiple source curves'))
                multiple_sources.setObjectName('sketchProjectionMultipleSources')
                panel.form.addRow(multiple_sources)
                destination = QtWidgets.QPushButton(tr('Choose target faces'))
                destination.setObjectName('sketchProjectionChooseTargetFaces')
                panel.form.addRow(destination)
                destination.setVisible(False)
                destination.clicked.connect(lambda: panel.call('finish_source_selection'))
                multiple_sources.toggled.connect(destination.setVisible)
                multiple_sources.toggled.connect(lambda checked: panel.session.set_multiple_sources(checked)
                                                if panel.session is not None else None)
            if original is None and not (intersection or sketch_pair or face_pair):
                keep_projection = QtWidgets.QCheckBox(tr('Projection Link'))
                keep_projection.setObjectName('sketchSurfaceProjectionLink')
                keep_projection.setChecked(True)
                keep_projection.setToolTip(tr('Keep the projection associative, or turn this off to retain exact independent curves.'))
                panel.form.addRow(keep_projection)

                def update_projection_link(enabled):
                    if panel.session is not None and panel.session.set_projection_link(enabled):
                        panel.apply_button.setText(tr('Apply Projection' if enabled else 'Keep Independent Curves'))

                keep_projection.toggled.connect(update_projection_link)
                mode_changed()
            pair_review = None
            if original is None and not (intersection or sketch_pair or face_pair):
                from UI.main.sketch_projection_pair_review import SketchProjectionPairReview
                pair_review = SketchProjectionPairReview(target_catalog, tr, panel)
                review_pairs = QtWidgets.QCheckBox(tr('Review Curve and Face Pairs'))
                review_pairs.setObjectName('sketchProjectionReviewPairs')
                review_pairs.setToolTip(tr('All pairs are included unless you explicitly uncheck them.'))
                review_pairs.toggled.connect(pair_review.set_show_all)
                panel.form.addRow(review_pairs)
                panel.form.addRow(pair_review)
            from UI.main.sketch_intersection_review import SketchIntersectionReview

            review = SketchIntersectionReview(tr, panel, projected=not (intersection or sketch_pair or face_pair))
            panel.form.addRow(review)
            panel.action_button(tr('Reselect Second Face' if locked else 'Reselect Both Faces' if face_pair else
                                   'Reselect Both Curves' if sketch_pair else 'Reselect Curve and Face'), 'reset_selection')
            manager.start_sketch_surface_projection(source_id, target_id, settings,
                                                    repair_id=repair_id, sketch_pair=sketch_pair, face_pair=face_pair,
                                                    translate=tr, target_catalog=target_catalog,
                                                    direction_reference=direction_reference)
            if target_picker is not None:
                target_picker.attach(manager.sketch_modifier)
            if pair_review is not None:
                pair_review.attach(manager.sketch_modifier)
            review.attach(manager.sketch_modifier)
            if sketch_pair or face_pair:
                session = manager.sketch_modifier

                def sync_pair_review(rows):
                    review.set_rows(rows)
                    picked = session.source is not None and session.face is not None
                    valid = bool(session.preview_links) and (not face_pair or bool(rows))
                    panel.apply_button.setEnabled(picked and valid)

                session.set_review_callback(sync_pair_review)
        except (ValueError, RuntimeError) as exc:
            self.report_status(tr(str(exc)))
            return False
        self.show_sketch_modifier_panel(panel)
        return True

    def start_sketch_vertex_projection(self):
        translate = getattr(getattr(self, 'shell_language', None), 'text', str)
        self.disable_active_tool()
        if not self.action_manager.sketch_editing:
            self.report_status(translate('Select a sketch plane first.'))
            return False
        try:
            return self.show_point_surface_projection(translate, vertex=True)
        except (ValueError, RuntimeError) as exc:
            self.report_status(translate(str(exc)))
            return False

    def show_point_surface_projection(self, translate, *, repair_id=None, vertex=False):
        from UI.main.sketch_point_surface_panel import PointSurfacePanel, PointSurfaceSession

        manager = self.action_manager
        session_type = PointSurfaceSession
        if vertex:
            from UI.main.sketch_vertex_surface_session import VertexSurfaceSession
            session_type = VertexSurfaceSession
        session = session_type(manager, translate, repair_id=repair_id)
        panel = PointSurfacePanel(session, self.stop_sketch_modifier, translate)
        session.panel = panel
        session.refresh_preview()
        manager.sketch_modifier = session
        self.show_sketch_modifier_panel(panel)
        return True

    def start_sketch_link_command(self, command, kind):
        self.disable_active_tool()
        manager = self.action_manager
        try:
            if not manager.sketch_editing:
                raise ValueError('Select a sketch plane first.')
            if command == 'project' and kind == 'entities':
                from UI.model.sketch_links import PROJECT_PICK_KINDS

                available = [entity for entity in PROJECT_PICK_KINDS if manager.sketch_link_sources(entity)]
                if not available:
                    raise ValueError('Project needs an earlier solid or sketch with projectable entities.')
                kind = next((entity for entity in available if manager.preselected_sketch_link_source(entity)),
                            available[0])
            source_id = None
            if (manager.preselected_sketch_link_source(kind) is None
                    and (command == 'include' or command == 'project' and kind in ('body', 'vertex', 'sketch_curve'))):
                title = 'Include 3D Geometry' if command == 'include' else 'Project'
                source_id = self.choose_sketch_link_source(kind, title)
                if source_id is None:
                    return False
            manager.start_sketch_link(command, kind, source_id)
        except (ValueError, RuntimeError) as exc:
            QtWidgets.QMessageBox.warning(self.window, command.title(), str(exc))
            return False
        session = manager.sketch_modifier
        if session.projection_picker_available:
            self.show_project_entities_panel(session)
        return True

    def show_project_entities_panel(self, session):
        from UI.main.sketch_tool_settings import SketchModifierPanel

        manager = self.action_manager
        panel = SketchModifierPanel('Project', None, self.stop_sketch_modifier)
        panel.session = session
        translate = getattr(getattr(self, 'shell_language', None), 'text', str)
        entities = QtWidgets.QComboBox()
        entities.setObjectName('sketchProjectionFilter')
        for kind, title in (('edge', 'Edges'), ('vertex', 'Vertices'), ('sketch_curve', 'Sketch curves'),
                            ('body', 'Bodies — silhouette')):
            entities.addItem(translate(title), kind)
            entities.model().item(entities.count() - 1).setEnabled(bool(manager.sketch_link_sources(kind)))
        entities.setCurrentIndex(entities.findData(session.kind))
        panel.label_field(translate('Selection Filter'), entities)
        keep_link = QtWidgets.QCheckBox(translate('Projection Link'))
        entity_link_preference = session.keep_projection_link
        independent_tip = 'Uncheck to keep an exact independent copy that will not update from the source.'

        def sync_link():
            current = panel.session
            supports_copy = current.independent_projection_available
            with QtCore.QSignalBlocker(keep_link):
                keep_link.setEnabled(supports_copy)
                keep_link.setChecked(entity_link_preference if supports_copy else True)
            keep_link.setToolTip(translate(independent_tip if supports_copy else
                                           'Whole-body silhouettes remain linked to the source solid.'))
            if supports_copy:
                current.set_projection_link(entity_link_preference)

        def change_link(checked):
            nonlocal entity_link_preference
            if panel.session.independent_projection_available:
                entity_link_preference = checked
                panel.session.set_projection_link(checked)

        keep_link.toggled.connect(change_link)
        panel.form.addRow(keep_link)
        sync_link()

        def switch_entities():
            old = panel.session
            kind = entities.currentData()
            if manager.sketch_modifier is not old or kind == old.kind:
                return
            sources = manager.sketch_link_sources(kind)
            if not sources:
                with QtCore.QSignalBlocker(entities):
                    entities.setCurrentIndex(entities.findData(old.kind))
                return
            source_id = next((feature.id for feature in sources if feature.id == old.source_id), None)
            if source_id is None and manager.preselected_sketch_link_source(kind) is None and kind in ('vertex', 'sketch_curve', 'body'):
                source_id = self.choose_sketch_link_source(kind, 'Project')
                if source_id is None:
                    with QtCore.QSignalBlocker(entities):
                        entities.setCurrentIndex(entities.findData(old.kind))
                    return
            try:
                manager.start_sketch_link('project', kind, source_id)
            except (ValueError, RuntimeError) as exc:
                with QtCore.QSignalBlocker(entities):
                    entities.setCurrentIndex(entities.findData(old.kind))
                self.report_status(str(exc))
                return
            old.close()
            panel.session = manager.sketch_modifier
            sync_link()

        entities.currentIndexChanged.connect(switch_entities)
        self.show_sketch_modifier_panel(panel)

    def choose_sketch_link_source(self, kind, title, *, allowed=None):
        sources = self.action_manager.sketch_link_sources(kind)
        if allowed is not None:
            sources = [item for item in sources if item.id in allowed]
        label = ('Source sketch' if kind == 'sketch_curve' else 'Source solid or surface feature' if kind == 'projection_face'
                 else 'Source solid feature')
        if not sources:
            raise ValueError(f'{label} must be available before this sketch in the Timeline.')
        if len(sources) == 1:
            return sources[0].id
        labels = [f'{i}. {feature.name}' for i, feature in enumerate(sources, 1)]
        choice, ok = self.panel_inputs.getItem(self.window, title, label, labels, 0, False)
        return sources[labels.index(choice)].id if ok else None

    def start_sketch_freedom_inspection(self):
        from UI.main.sketch_freedom_panel import SketchFreedomPanel
        from UI.model.sketch_freedom_inspector import SketchFreedomSession

        manager = self.action_manager
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        if (not manager.sketch_editing or not manager.scene_selection_enabled()
                or manager.sketch_modifier is not None or manager.active_tool is not None):
            self.report_status(translate('Finish the active sketch tool before inspecting freedom.'))
            return False
        try:
            manager._prepare_named_sketch()
            session = SketchFreedomSession(manager)
            manager.sketch_modifier = session
            panel = SketchFreedomPanel(session, self.stop_sketch_modifier, translate)
            self.show_sketch_modifier_panel(panel)
            return True
        except (ValueError, RuntimeError) as exc:
            if isinstance(manager.sketch_modifier, SketchFreedomSession):
                manager.sketch_modifier.close()
                manager.sketch_modifier = None
            self.report_status(translate(str(exc)))
            return False

    def start_sketch_relation_review(self, *, datum=False):
        from UI.main.sketch_relation_review_panel import SketchRelationReviewPanel
        from UI.model.sketch_relation_review import SketchRelationReviewSession

        manager = self.action_manager
        translate = getattr(getattr(self, 'shell_language', None), 'text', lambda value: value)
        if (not manager.sketch_editing or not manager.scene_selection_enabled()
                or manager.sketch_modifier is not None or manager.active_tool is not None):
            self.report_status(translate('Finish the active sketch tool before automatic review.'))
            return False
        try:
            manager._prepare_named_sketch()
            session = SketchRelationReviewSession(manager, translate)
            manager.sketch_modifier = session
            panel = SketchRelationReviewPanel(session, self.stop_sketch_modifier, translate)
            if datum:
                panel.scope.setCurrentIndex(panel.scope.findData('datum'))
            self.show_sketch_modifier_panel(panel)
            return True
        except (ValueError, RuntimeError) as exc:
            if isinstance(manager.sketch_modifier, SketchRelationReviewSession):
                manager.sketch_modifier.close()
                manager.sketch_modifier = None
            self.report_status(translate(str(exc)))
            return False

    def start_sketch_autoconstrain(self):
        from UI.main.sketch_tool_settings import SketchModifierPanel
        from UI.model.sketch_autoconstrain import ANGLE_TOLERANCE, SketchAutoConstrainSession
        manager = self.action_manager
        if (not manager.sketch_editing or not manager.scene_selection_enabled()
                or manager.sketch_modifier is not None or manager.active_tool is not None):
            self.report_status('Finish the active tool before reviewing automatic constraints.')
            return False
        if not manager.history_selection_items:
            self.report_status('Select one or more native straight sketch segments first.')
            return False
        try:
            manager._prepare_named_sketch()
            session = SketchAutoConstrainSession(manager)
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return False
        manager.sketch_modifier = session
        panel = SketchModifierPanel('AutoConstrain', 'Apply selected', self.stop_sketch_modifier)
        panel.done_button.setText('Cancel')
        controls = []
        for suggestion in session.suggestions:
            toggle = QtWidgets.QCheckBox(suggestion.label)
            toggle.setChecked(True)
            controls.append((toggle, suggestion))
            panel.form.addRow(toggle)

        def review():
            count = session.review(suggestion for toggle, suggestion in controls if toggle.isChecked())
            panel.apply_button.setEnabled(bool(count))
            panel.set_message(f'{count} safe constraints selected. Only Apply changes the sketch.')

        for toggle, _ in controls:
            toggle.toggled.connect(review)
        self.report_status(f'Review horizontal/vertical suggestions within {ANGLE_TOLERANCE:g}°. Nothing is applied yet.')
        self.show_sketch_modifier_panel(panel)
        session.hover()
        return True

    def start_sketch_autoconstrain_from_datum(self):
        from UI.main.sketch_tool_settings import SketchModifierPanel
        from UI.model.sketch_autoconstrain_datum import SketchDatumConstrainSession
        manager = self.action_manager
        if (not manager.sketch_editing or not manager.scene_selection_enabled()
                or manager.sketch_modifier is not None or manager.active_tool is not None):
            self.report_status('Finish the active tool before reviewing datum dimensions.')
            return False
        if len(manager._selected_sketch_points()) < 2:
            self.report_status('Select at least two named sketch points, including the datum.')
            return False
        try:
            manager._prepare_named_sketch()
            session = SketchDatumConstrainSession(manager)
        except (ValueError, RuntimeError) as exc:
            self.report_status(str(exc))
            return False
        manager.sketch_modifier = session
        panel = SketchModifierPanel('AutoConstrain From Datum', 'Apply selected', self.stop_sketch_modifier)
        panel.done_button.setText('Cancel')
        panel.apply_button.setEnabled(False)
        datum = QtWidgets.QComboBox()
        datum.addItem('Choose a selected point…', None)
        for name in session.points:
            datum.addItem(name, name)
        panel.label_field('Datum', datum)
        options = QtWidgets.QWidget(panel)
        rows = QtWidgets.QVBoxLayout(options)
        rows.setContentsMargins(0, 0, 0, 0)
        panel.form.addRow(options)
        controls = []

        def report(count):
            panel.apply_button.setEnabled(bool(count))
            if session.datum is None:
                panel.set_message('Choose the reference point. No geometry will be moved.')
            else:
                panel.set_message(f'{count} independent dimensions selected. Apply to keep them.')

        def review():
            report(session.review(item for toggle, item in controls if toggle.isChecked()))

        def choose():
            while rows.count():
                control = rows.takeAt(0).widget()
                control.hide()
                control.deleteLater()
            controls.clear()
            session.choose_datum(datum.currentData())
            for suggestion in session.suggestions:
                toggle = QtWidgets.QCheckBox(suggestion.label)
                toggle.setChecked(True)
                toggle.toggled.connect(review)
                controls.append((toggle, suggestion))
                rows.addWidget(toggle)
            report(len(session.suggestions))

        datum.currentIndexChanged.connect(choose)
        self.report_status('Choose the reference point. No geometry will be moved.')
        self.show_sketch_modifier_panel(panel)
        return True

    def stop_sketch_modifier(self):
        if not self.action_manager.stop_sketch_modifier():
            return False
        self.update_tool_state()
        return True

    def disable_active_tool(self, *, cancel_drawing=False):
        manager = self.action_manager
        if (spatial := getattr(manager, 'inline_spatial_session', None)) is not None:
            spatial.stop()
        if getattr(manager, 'sketch_modifier', None) is not None:
            self.stop_sketch_modifier()
        tool = manager.active_tool
        if tool is None:
            return
        discard_spline = cancel_drawing and tool.is_drawing and tool.type in SPLINE_TOOLS
        tool.stop_drawing()
        # Remove unfinished input while retaining completed line segments and shapes.
        complete = bool(tool.points) if tool.type == 'point' else bool(sketch_edges([tool], manager.active_normal))
        if discard_spline or not complete:
            sketch = manager.get_current_sketch_data()
            if sketch:
                for index, candidate in enumerate(sketch["sketch_func"]):
                    if candidate is tool:
                        del sketch["sketch_func"][index]
                        break
            for actor in tool.render_obj["points"]:
                manager.plotter.remove_actor(actor)
            if discard_spline and complete:
                manager.redraw_sketch_geometry()
        manager.active_tool = None
        if complete and not discard_spline:
            manager.publish_sketch_constraints(tool)
        if (arc := getattr(tool, 'chain_arc', None)) is not None and any(
                item is arc for item in (manager.get_current_sketch_data() or {}).get('sketch_func', ())):
            # Publish the completed arc even when the trailing Line placeholder
            # has no segment, or when the last segment has no inferred rules.
            manager.publish_sketch_constraints(arc)
        self.update_tool_state()
