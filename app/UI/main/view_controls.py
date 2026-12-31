"""Document-specific camera, bookmarks and display controls."""
from PySide6 import QtCore, QtGui, QtWidgets
from copy import deepcopy
from vtkmodules.vtkRenderingAnnotation import vtkAxesActor

from UI.main.canvas_environment import EnvironmentControls
from UI.main.ground_plane import GroundPlane
from UI.main.canvas_full_screen import CanvasFullScreen
from UI.main.display_edge_overlay import DisplayEdgeOverlay
from UI.main.graphics_menu import GraphicsMenu
from UI.main.hybrid_projection import HybridProjection
from UI.main.hidden_edge_dialog import HiddenEdgeDialog
from UI.main.icons import tool_icon
from UI.main.layout_grid import (LayoutGridDialog, LayoutGridOverlay, SecondaryLayoutGrid,
                                 SnapIncrementDialog, grid_reference_planes, layout_grid_plan)
from UI.main.move_increment_dialog import MoveIncrementDialog
from UI.main.named_views_dialog import NamedViewsDialog
from UI.main.navigation_cube import CUBE_SIZES
from UI.main.navigation_ui_menu import bind_navigation_text, navigation_text, show_current_icon
from UI.main.viewport_focus import ViewportFocus
from UI.main.viewport_origin import ViewportOriginOutlines
from UI.main.viewport_surface_style import apply_viewport_surface_style
from UI.model.viewport_display_state import ViewportDisplayState
from UI.model.incremental_move import DEFAULT_MOVE_INCREMENTS, validate_move_increments
from UI.model.multi_view_scene import MultiViewScene
from UI.model.document_view import validate_document_view
from UI.model.display_styles import DEFAULT_EDGE_STRENGTH, DISPLAY_LABELS, DISPLAY_STYLES, validate_hidden_edges
from UI.model.layout_grid import validate_layout_grid, validate_snap_increment
from UI.model.named_views import NamedViewDraft
from UI.model.object_visibility import CATEGORY_LABELS
from UI.model.modeling_orientation import DEFAULT_MODELING_ORIENTATION, equivalent_cube_front, front_from_camera
from UI.model.view_projection import project_camera


def cube_navigation_allowed(owner):
    """Camera-only gestures may coexist with a non-modal, embedded design tool."""
    manager = owner.action_manager
    sketch = getattr(manager, 'sketch_editing', False)
    if ((getattr(manager, 'pending_sketch', False) and not sketch)
            or getattr(manager, 'selecting_sketch_plane', False)
            or getattr(owner, 'timeline_preview', None) is not None
            or QtWidgets.QApplication.activeModalWidget() is not None):
        return False

    printing = getattr(owner, 'printing_workspace', None)
    if isinstance(printing, QtWidgets.QWidget) and not printing.isHidden():
        return False

    inputs = getattr(owner, 'panel_inputs', None)
    input_dialog = getattr(inputs, 'active_dialog', None)
    operation = getattr(owner, 'active_operation_dialog', None)
    if sketch:
        # Navigation is allowed only for the actual sketch, never for a
        # modal or underlying design operation competing for input.
        return not getattr(manager, 'interaction_locked', False) and input_dialog is None and operation is None
    if not getattr(manager, 'interaction_locked', False) and input_dialog is None:
        return True

    # Do not relax the generic model lock: it also covers Timeline playback,
    # animation and other jobs with no embedded operation. Check the actual
    # parent, not a stale dialog pointer left over from a transition.
    dialog = input_dialog if input_dialog is not None else operation
    content = getattr(owner, 'operation_content', None)
    return (isinstance(dialog, QtWidgets.QWidget) and isinstance(content, QtWidgets.QWidget)
            and content.isAncestorOf(dialog) and not dialog.isWindow() and not dialog.isHidden())


class _ViewportScale(QtCore.QObject):
    """Reapply device-pixel line widths when the window changes displays."""

    def __init__(self, viewport, refresh):
        super().__init__(viewport)
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(refresh)
        viewport.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QtCore.QEvent.DevicePixelRatioChange:
            self.timer.start(0)
        return False


class ViewControls:
    def __init__(self, owner):
        self.owner = owner
        self.named = {}
        self.display = 'shaded'
        self.edge_dimming_preview = None
        self.edge_style_preview = None
        self.grid = False
        self.layout_grid = validate_layout_grid(None)
        self.grid_preview = None
        self.grid_preview_pane = None
        self.grid_preview_visible = True
        self.sketch_snap_mm = None
        self.grid_lock_mm = None
        self.grid_overlay = LayoutGridOverlay(owner, self)
        self.edge_overlay = DisplayEdgeOverlay(owner.plotter.renderer)
        viewport = getattr(owner, 'viewport', owner.plotter)
        self._viewport_scale = (_ViewportScale(viewport, self.refresh_display)
                                if isinstance(viewport, QtWidgets.QWidget) else None)
        self.viewport_scene = None
        self.viewport_focus = None
        self.secondary_overlays = {}
        self.secondary_origins = {}
        self.secondary_grids = {}
        self.viewport_display = ViewportDisplayState()
        self.hybrid_projection = HybridProjection(owner, self.camera, self.sync_projection,
                                                 self._camera_commands_allowed)
        owner.model_browser.body_visibility_changed.connect(self.refresh_model_style)
        self.menu = owner.view_menu
        self.menu.setToolTipsVisible(True)
        other_actions = tuple(self.menu.actions())
        first = other_actions[0] if other_actions else None
        self.projection_menu = QtWidgets.QMenu('Camera', self.menu)
        self.projection_menu.setIcon(tool_icon('projection'))
        self.projection_options = {}
        group = QtGui.QActionGroup(self.projection_menu)
        for parallel, label in ((True, 'Orthographic'), (False, 'Perspective')):
            action = self.projection_menu.addAction(label)
            action.setCheckable(True)
            group.addAction(action)
            action.triggered.connect(lambda _checked=False, parallel=parallel: self.set_projection(parallel))
            self.projection_options[parallel] = action
        hybrid_action = self.projection_menu.addAction('Perspective with Ortho Faces')
        hybrid_action.setCheckable(True)
        group.addAction(hybrid_action)
        hybrid_action.triggered.connect(self.enable_hybrid_projection)
        self.projection_options['orthofaces'] = hybrid_action
        self.projection_menu.aboutToShow.connect(self.sync_projection)

        self.style_menu = QtWidgets.QMenu('Visual Style', self.menu)
        self.menu.insertMenu(first, self.style_menu)
        self.style_actions = {}
        style_group = QtGui.QActionGroup(self.style_menu)
        for key, title in DISPLAY_LABELS.items():
            if key == 'wireframe' or key == 'xray':
                self.style_menu.addSeparator()
            action = self.style_menu.addAction(tool_icon(f'style_{key}'), title)
            action.setCheckable(True)
            style_group.addAction(action)
            action.triggered.connect(lambda _checked=False, key=key: self.set_display(key))
            self.style_actions[key] = action
        self.style_menu.addSeparator()
        self.dim_edges_action = self.style_menu.addAction('Hidden Edge Dimming…', self.edit_hidden_edges)
        self.style_menu.aboutToShow.connect(self.sync_visual_style)
        self.component_colors_action = QtGui.QAction('Component Color Cycling', self.menu)
        self.component_colors_action.setIcon(tool_icon('appearance'))
        self.component_colors_action.setCheckable(True)
        self.component_colors_action.setProperty('shortcutLabel', 'Shift+N')
        self.component_colors_action.setToolTip('Temporarily tint solid bodies by component without editing Appearance.')
        self.component_colors_action.triggered.connect(self.set_component_color_cycling)
        self.menu.insertAction(first, self.component_colors_action)
        self.environment = EnvironmentControls(owner, self.menu, first, self._environment_changed)
        self.environment.menu.setToolTipsVisible(True)
        self.environment.menu.aboutToShow.connect(self._sync_environment_commands)
        self.ground_visible = False
        self.ground = None
        self.environment.menu.addSeparator()
        self.ground_action = self.environment.menu.addAction('Ground Plane')
        self.ground_action.setCheckable(True)
        self.ground_action.setToolTip('Show a display-only floor in the shaded Design viewport')
        self.ground_action.triggered.connect(self.set_ground_plane)
        self.ground_shadow_visible = False
        self.ground_shadow_action = self.environment.menu.addAction('Ground Shadow')
        self.ground_shadow_action.setCheckable(True)
        self.ground_shadow_action.setEnabled(False)
        self.ground_shadow_action.setToolTip('Cast a directional shadow from visible solid bodies onto the ground')
        self.ground_shadow_action.triggered.connect(self.set_ground_shadow)
        self.ground_reflection_visible = False
        self.ground_reflection_action = self.environment.menu.addAction('Ground Reflection')
        self.ground_reflection_action.setCheckable(True)
        self.ground_reflection_action.setEnabled(False)
        self.ground_reflection_action.setToolTip('Show a neutral mirror of visible solid bodies in the ground')
        self.ground_reflection_action.triggered.connect(self.set_ground_reflection)
        self.graphics = GraphicsMenu(owner, self.menu, first)
        self.visibility_menu = QtWidgets.QMenu('Object Visibility', self.menu)
        self.visibility_menu.setIcon(tool_icon('nav_look'))
        self.visibility_menu.setToolTipsVisible(True)
        self.menu.insertMenu(first, self.visibility_menu)
        self.visibility_actions = {}
        for category, label in CATEGORY_LABELS.items():
            action = self.visibility_menu.addAction(label)
            action.setCheckable(True)
            action.setToolTip('Show or hide this category without changing individual Browser visibility')
            action.triggered.connect(lambda checked, key=category: self.set_object_category(key, checked))
            self.visibility_actions[category] = action
        self.plane_labels_action = None
        if (labels := getattr(owner.action_manager, 'datum_plane_labels', None)) is not None:
            self.plane_labels_action = self.visibility_menu.addAction('Plane Names')
            self.plane_labels_action.setCheckable(True)
            self.plane_labels_action.setToolTip('Show names of visible parametric construction planes')
            self.plane_labels_action.triggered.connect(self.set_plane_labels_visible)
            if hasattr(owner, 'settings'):
                labels.set_visible(owner.settings.value('view/plane_names', True, type=bool))
        self.visibility_menu.aboutToShow.connect(self.sync_object_visibility)
        self.sync_object_visibility()
        self.menu.insertMenu(first, self.projection_menu)

        self.grid_action = QtGui.QAction('Layout Grid', self.menu)
        self.grid_action.setCheckable(True)
        self.grid_action.toggled.connect(self.set_grid)
        self.axes_action = QtGui.QAction('Show origin axes', self.menu)
        self.axes_action.setCheckable(True)
        self.axes_action.setChecked(True)
        self.axes_action.toggled.connect(lambda visible: self.set_origin_axes(visible))
        self.set_origin_axes(True)
        self.axes_action.toggled.connect(owner.plotter.render)

        self.menu.addSeparator()
        self.more_view_menu = self.menu.addMenu('More View Commands')
        self.more_view_menu.setIcon(tool_icon('nav_more'))
        for action in other_actions:
            self.more_view_menu.addAction(action)
            self.menu.removeAction(action)
        self.named_menu = self.more_view_menu.addMenu('Named Views')
        self.named_menu.setToolTipsVisible(True)
        self.named_menu.aboutToShow.connect(self.refresh_named_menu)
        home = self.more_view_menu.addMenu('Home View')
        self.home_options = self._add_home_commands(home)
        home.aboutToShow.connect(lambda: self._sync_home_commands(self.home_options))
        self.cube_menu = None
        if cube := getattr(owner, 'navigation_cube', None):
            self.cube_menu = QtWidgets.QMenu(owner.window)
            self.cube_menu.setAccessibleName('ViewCube commands')
            self.cube_menu.addAction('Home', self.go_home)
            self.cube_menu.addSeparator()
            self.cube_menu.addActions(self.projection_menu.actions())
            self.cube_menu.addSeparator()
            self.cube_home_options = self._add_home_commands(self.cube_menu)
            self.cube_menu.addSeparator()
            self.set_front_action = self.cube_menu.addAction('Set Current View as Front', self.set_current_view_as_front)
            self.set_top_action = self.cube_menu.addAction('Set Current View as Top', self.set_current_view_as_top)
            self.reset_front_action = self.cube_menu.addAction('Reset ViewCube Orientation', self.reset_front_view)
            self.cube_menu.setToolTipsVisible(True)
            self.cube_menu.addSeparator()
            presets = self.cube_menu.addMenu('ViewCube Size')
            size_group = QtGui.QActionGroup(presets)
            self.cube_sizes = {}
            for name, size in (('Automatic', None), *reversed(tuple(CUBE_SIZES.items()))):
                action = presets.addAction(name)
                action.setCheckable(True)
                size_group.addAction(action)
                action.triggered.connect(lambda _checked=False, size=size: self.set_cube_size(size))
                self.cube_sizes[size] = action
            self.cube_menu.aboutToShow.connect(self._sync_cube_menu)
            cube.menuRequested.connect(self.cube_menu.popup)
        self.more_view_menu.addAction(tool_icon('nav_orbit'), 'Orbit around selection', self.center_on_selection)
        self.menu.addSeparator()
        self.full_screen = CanvasFullScreen(
            owner.window, lambda title: owner.shell_language.text(title) if hasattr(owner, 'shell_language') else title)
        self.menu.addAction(self.full_screen.command)
        self.menu.aboutToShow.connect(self.full_screen.sync)
        self.viewport_menu = getattr(owner, 'viewport_layout_menu', None)
        if self.viewport_menu is None:
            self.viewport_menu = QtWidgets.QMenu('Viewports', self.menu)
        self.viewport_actions = {}
        viewport_group = QtGui.QActionGroup(self.viewport_menu)
        for key, label in (('single', 'Single View'), ('quad', 'Multiple Views')):
            action = self.viewport_menu.addAction(label)
            action.setCheckable(True)
            viewport_group.addAction(action)
            action.triggered.connect(lambda _checked=False, layout=key: self.set_viewport_layout(layout))
            self.viewport_actions[key] = action
        self.viewport_menu.addSeparator()
        self.reset_viewports_action = self.viewport_menu.addAction('Reset Views', self.reset_viewports)
        self.sync_viewports_action = self.viewport_menu.addAction('Synchronize Views')
        self.sync_viewports_action.setCheckable(True)
        self.sync_viewports_action.triggered.connect(self.synchronize_viewports)
        self.viewport_menu.addSeparator()
        self.active_style_menu = self.viewport_menu.addMenu('Active View: Visual Style')
        self.active_style_menu.addActions(self.style_menu.actions())
        self.active_camera_menu = self.viewport_menu.addMenu('Active View: Camera')
        self.active_camera_menu.addActions(self.projection_menu.actions())
        self.active_camera_menu.aboutToShow.connect(self.sync_projection)
        self.active_grid_menu = self.viewport_menu.addMenu('Active View: Layout Grid')
        self.pane_grid_action = self.active_grid_menu.addAction('Show Grid in This View')
        self.pane_grid_action.setCheckable(True)
        self.pane_grid_action.triggered.connect(self.set_pane_grid_visible)
        self.active_grid_menu.addAction('Grid Settings for This View…', lambda: self.edit_grid_settings(local=True))
        self.reset_pane_grid_action = self.active_grid_menu.addAction('Use Document Grid', self.reset_pane_grid)
        self.active_grid_menu.aboutToShow.connect(self.sync_pane_grid_menu)
        self.active_style_menu.aboutToShow.connect(self.sync_visual_style)
        self.copy_viewport_style_action = self.viewport_menu.addAction('Apply Style to All Views',
                                                                       self.copy_active_style)

        self.viewport_menu.aboutToShow.connect(self.sync_viewport_menu)
        self.menu.aboutToShow.connect(self.sync_display_menu)
        for popup in (self.more_view_menu, home, self.cube_menu, self.environment.menu, self.visibility_menu):
            if popup is not None:
                bind_navigation_text(owner, popup)
        self.sync_viewport_menu()
        self.set_display(self.display)

    def _tr(self, source):
        return navigation_text(self.owner, source)

    @property
    def camera(self):
        return self.owner.camera_transition

    def _camera_commands_allowed(self):
        manager = self.owner.action_manager
        panel = getattr(self.owner, 'panel_inputs', None)
        operation = getattr(self.owner, 'active_operation_dialog', None)
        locked = manager.interaction_locked and not (getattr(operation, 'measure_read_only', False)
                                                      or getattr(operation, 'scene_read_only', False))
        return not (locked or manager.sketch_editing or manager.pending_sketch
                    or manager.selecting_sketch_plane or getattr(panel, 'active_dialog', None) is not None)

    def bind_viewport_layout(self):
        if self.viewport_scene is not None:
            return
        owner = self.owner
        self.viewport_scene = MultiViewScene(owner.plotter, before_activate=self.camera.stop,
                                             after_activate=self.refresh_viewport_layout,
                                             after_mirror_sync=self._sync_mirror_surface,
                                             extra_geometry=owner.action_manager.shared_selection_geometry,
                                             datum_labels=owner.action_manager.shared_datum_labels,
                                             after_camera_sync=self._sync_secondary_grid,
                                             excluded_geometry=[part[0] for part in LayoutGridOverlay.PARTS],
                                             show_chrome=True, modeling_orientation=getattr(
                                                 owner.action_manager, 'modeling_orientation', DEFAULT_MODELING_ORIENTATION))
        self.viewport_scene.cube_front = getattr(owner.action_manager, 'cube_front', 0)
        # Installed last so press/wheel reaches the existing gesture and CAD
        # input handlers only after the pane has its proper canonical renderer.
        self.viewport_focus = ViewportFocus(owner.plotter, self.viewport_scene, self._camera_commands_allowed)
        owner.mouse_navigation.input_rect = self.viewport_focus.viewport_rect
        owner.scene_selection.input_rect = self.viewport_focus.viewport_rect
        owner.plotter.destroyed.connect(self.close_viewport_layout)
        self.sync_viewport_menu()

    def close_viewport_layout(self):
        for overlay in self.secondary_overlays.values():
            overlay.close()
        self.secondary_overlays.clear()
        for overlay in self.secondary_origins.values():
            overlay.close()
        self.secondary_origins.clear()
        for grid in self.secondary_grids.values():
            grid.close()
        self.secondary_grids.clear()
        if self.viewport_scene is not None:
            self.viewport_scene.close()

    def sync_viewport_menu(self):
        scene = self.viewport_scene
        layout = scene.layout if scene is not None else 'single'
        allowed = scene is not None and self._camera_commands_allowed()
        for option, action in self.viewport_actions.items():
            action.setChecked(option == layout)
            action.setEnabled(bool(allowed))
        self.reset_viewports_action.setEnabled(bool(allowed and layout == 'quad'))
        self.sync_viewports_action.setEnabled(bool(allowed and layout == 'quad'))
        self.sync_viewports_action.setChecked(bool(scene and scene.synchronized))
        self.copy_viewport_style_action.setEnabled(bool(allowed and layout == 'quad'))
        self.active_style_menu.menuAction().setVisible(layout == 'quad')
        self.active_camera_menu.menuAction().setVisible(layout == 'quad')
        self.active_grid_menu.menuAction().setVisible(layout == 'quad')
        self.active_grid_menu.setEnabled(allowed and layout == 'quad')
        self.active_style_menu.setEnabled(allowed)
        self.active_camera_menu.setEnabled(allowed)


    def set_viewport_layout(self, layout):
        if self.viewport_scene is None or not self._camera_commands_allowed():
            self.sync_viewport_menu()
            return False
        scene = self.viewport_scene
        if layout == 'quad' and scene.layout == 'single':
            self.viewport_display.initialize(self.display, self.hybrid_projection.enabled)
            self.viewport_display.set(scene.active, self.display, self.hybrid_projection.enabled)
        changed = scene.set_layout(layout)
        if changed and (documents := getattr(self.owner, 'documents', None)) is not None:
            documents.refresh()
        return changed

    def synchronize_viewports(self, checked):
        scene = self.viewport_scene
        if scene is None or scene.layout != 'quad' or not self._camera_commands_allowed():
            self.sync_viewport_menu()
            return False
        scene.set_synchronized(checked)
        self.owner.plotter.render()
        if (documents := getattr(self.owner, 'documents', None)) is not None:
            documents.refresh()
        return True

    def reset_viewports(self):
        if self.viewport_scene is None or not self._camera_commands_allowed():
            return False
        return self.viewport_scene.reset_from_current()

    def _active_display_pane(self):
        scene = self.viewport_scene
        return scene.active if scene is not None and scene.layout == 'quad' else None

    def _remember_active_display(self):
        if (key := self._active_display_pane()) is not None:
            self.viewport_display.set(key, self.display, self.hybrid_projection.enabled)

    def copy_active_style(self):
        scene = self.viewport_scene
        if self._active_display_pane() is None or not self._camera_commands_allowed():
            return False
        for key in scene.cameras:
            self.viewport_display.set(key, self.display, self.viewport_display.uses_hybrid(key))
        self.refresh_display()
        if (documents := getattr(self.owner, 'documents', None)) is not None:
            documents.refresh()
        return True

    def refresh_viewport_layout(self):
        if (key := self._active_display_pane()) is not None:
            self.display = self.viewport_display.style(key, self.display)
            self.hybrid_projection.set_enabled(self.viewport_display.uses_hybrid(key))
        self.sync_display_actions()
        self.refresh_display()
        self.sync_projection()
        self.sync_viewport_menu()

    def _sync_mirror_surface(self, renderer, mirror):
        if (scene := self.viewport_scene) is None:
            return
        key = next((key for key, pane in scene.secondary.items() if pane.renderer == renderer), None)
        if key is None:
            return
        mode = self.viewport_display.style(key, self.display)
        overlay = self.secondary_overlays.get(renderer)
        actor = mirror.actor('main_part')
        apply_viewport_surface_style(actor, mode, linework=bool(overlay and overlay.installed))
        if actor is not None:
            self.owner.model_browser.set_actor_surface_textures(actor, enabled=DISPLAY_STYLES[mode].faces)
        renderer.SetUseHiddenLineRemoval(DISPLAY_STYLES[mode].depth_mask)
        self._sync_secondary_origin(renderer, mirror)

    def _sync_secondary_origin(self, renderer, mirror):
        names = self.owner.action_manager.start_helper_planes
        origin_props = {name: actor for name in names if (actor := mirror.actor(name)) is not None}
        if origin_props:
            if renderer not in self.secondary_origins:
                self.secondary_origins[renderer] = ViewportOriginOutlines(renderer)
            self.secondary_origins[renderer].sync(origin_props)
        elif renderer in self.secondary_origins:
            self.secondary_origins.pop(renderer).close()

    def _sync_secondary_grid(self, renderer):
        scene = self.viewport_scene
        slot = next((key for key, pane in scene.secondary.items() if pane.renderer == renderer), None) if scene else None
        visible, _ = self.grid_configuration(slot)
        if visible or renderer in self.secondary_grids:
            if renderer not in self.secondary_grids:
                self.secondary_grids[renderer] = SecondaryLayoutGrid(renderer)
            self.secondary_grids[renderer].refresh(self, self.owner.action_manager, pane=slot)

    def _render_secondary_styles(self, high_contrast):
        scene = self.viewport_scene
        if scene is None:
            return
        panes = {pane.renderer: (key, pane.mirror.actor('main_part')) for key, pane in scene.secondary.items()}
        for overlays in (self.secondary_overlays, self.secondary_origins, self.secondary_grids):
            for renderer in tuple(overlays):
                if renderer not in panes:
                    overlays.pop(renderer).close()
        browser = self.owner.model_browser
        part = self.owner.action_manager.current_part
        for renderer, (key, actor) in panes.items():
            self._sync_secondary_origin(renderer, scene.secondary[key].mirror)
            axes = self.owner.model_origin_axes
            # The non-pickable world-axis prop is renderer-agnostic and
            # already shares visibility with the Origins category checkbox.
            if isinstance(axes, vtkAxesActor) and not renderer.HasViewProp(axes):
                renderer.AddViewProp(axes)
            overlay = self.secondary_overlays.get(renderer)
            if overlay is None:
                overlay = self.secondary_overlays[renderer] = DisplayEdgeOverlay(
                    renderer, shared_geometry=self.edge_overlay)
            mode = self.viewport_display.style(key, self.display)
            linework = self._show_edges(overlay, mode, part, actor, high_contrast, manage_depth_mask=False)
            apply_viewport_surface_style(actor, mode, linework=linework)
            if actor is not None:
                browser.set_actor_surface_textures(actor, enabled=DISPLAY_STYLES[mode].faces)
            self._sync_inspection_opacity(actor)
            renderer.SetUseHiddenLineRemoval(DISPLAY_STYLES[mode].depth_mask)

    def sync_grid_lock_menu(self):
        self.axes_action.setText(self._tr('Show origin axes'))
        if (action := getattr(self, 'grid_lock_action', None)) is not None:
            action.setChecked(self.grid_lock_mm is not None)
        if (action := getattr(self, 'sketch_increment_action', None)) is not None:
            action.setEnabled(self.grid_lock_mm is None)

    def set_grid_lock(self, enabled):
        owner = self.owner
        if enabled and self.grid_lock_mm is None:
            if owner.action_manager.sketch_editing:
                # The design grid is not on screen during an edit; use its
                # last visible spacing rather than the sketch camera.
                plan = self.grid_overlay.last
            else:
                plan = layout_grid_plan(owner.plotter.renderer, self, owner.action_manager, include_hidden=True,
                                        pane=self._active_display_pane())
            _, grid = self.grid_configuration(self._active_display_pane(), preview=False)
            step = plan.step if plan is not None else grid['major_mm'] / grid['subdivisions']
            try:
                self.grid_lock_mm = validate_snap_increment(step)
            except ValueError as exc:
                owner.report_status(str(exc))
                self.sync_grid_lock_menu()
                return False
        elif not enabled:
            self.grid_lock_mm = None
        self.apply_sketch_increment(self.sketch_snap_mm)
        self.sync_grid_lock_menu()
        self.refresh_grid()
        owner.plotter.render()
        if (documents := getattr(owner, 'documents', None)) is not None:
            documents.refresh()
        return True

    def sync_move_increment_action(self):
        if (action := getattr(self, 'incremental_move_action', None)) is not None:
            action.setChecked(self.owner.action_manager.move_increments['enabled'])

    def set_incremental_move(self, enabled):
        manager = self.owner.action_manager
        manager.move_increments = {**manager.move_increments, 'enabled': bool(enabled)}
        if (documents := getattr(self.owner, 'documents', None)) is not None:
            documents.refresh()

    def edit_move_increments(self):
        owner = self.owner
        manager = owner.action_manager
        dialog = MoveIncrementDialog(manager.move_increments, manager.document_units, owner.window)
        if owner.panel_inputs.exec_dialog(dialog) != QtWidgets.QDialog.Accepted:
            return False
        manager.move_increments = dialog.settings()
        self.sync_move_increment_action()
        if (documents := getattr(owner, 'documents', None)) is not None:
            documents.refresh()
        return True

    def set_origin_axes(self, visible):
        self.owner.action_manager.object_visibility.set(self.owner.model_origin_axes, 'origin', visible)

    def _visibility_commands_allowed(self):
        manager = self.owner.action_manager
        panel = getattr(self.owner, 'panel_inputs', None)
        return not (manager.interaction_locked or manager.selecting_sketch_plane
                    or manager.profile_selection_callback is not None
                    or getattr(panel, 'active_dialog', None) is not None)

    def sync_object_visibility(self):
        state = self.owner.action_manager.object_visibility
        allowed = self._visibility_commands_allowed()
        for category, action in self.visibility_actions.items():
            with QtCore.QSignalBlocker(action):
                action.setChecked(state.visible(category))
                action.setEnabled(allowed)

        if (action := getattr(self, 'plane_labels_action', None)) is not None:
            with QtCore.QSignalBlocker(action):
                action.setChecked(bool(self.owner.action_manager.datum_plane_labels.visible))
                action.setEnabled(allowed)

    def set_plane_labels_visible(self, visible):
        if not self._visibility_commands_allowed():
            self.sync_object_visibility()
            return False
        self.owner.action_manager.datum_plane_labels.set_visible(visible)
        if hasattr(self.owner, 'settings'):
            self.owner.settings.setValue('view/plane_names', bool(visible))
        self.owner.plotter.render()
        self.sync_object_visibility()
        return True

    def set_object_category(self, category, visible):
        if not self._visibility_commands_allowed():
            self.sync_object_visibility()
            return False
        state = self.owner.action_manager.object_visibility
        hidden = state.hidden - {category} if visible else state.hidden | {category}
        if hidden != state.hidden:
            self.owner.action_manager.set_hidden_object_categories(hidden)
            self.owner.plotter.render()
            if (documents := getattr(self.owner, 'documents', None)) is not None:
                documents.refresh()
        self.sync_object_visibility()
        return True

    def sync_projection(self):
        self.edge_overlay.sync_camera()
        current = 'orthofaces' if self.hybrid_projection.enabled else bool(self.camera.camera.GetParallelProjection())
        for choice, action in self.projection_options.items():
            action.setChecked(current == choice)
            action.setEnabled(self._camera_commands_allowed())

    def enable_hybrid_projection(self):
        if not self._camera_commands_allowed():
            self.owner.report_status(self._tr('Finish the active operation before switching projection.'))
            self.sync_projection()
            return False
        self.hybrid_projection.set_enabled(True)
        self._remember_active_display()
        self.sync_projection()
        if (documents := getattr(self.owner, 'documents', None)) is not None:
            documents.refresh()
        return True

    def toggle_projection(self):
        return self.set_projection(not self.camera.camera.GetParallelProjection())

    def set_projection(self, parallel):
        if not self._camera_commands_allowed():
            self.owner.report_status(self._tr('Finish the active operation before switching projection.'))
            self.sync_projection()
            return False
        before = self.camera.snapshot()
        after = None
        if before['parallel'] != parallel:
            width, height = self.owner.plotter.renderer.GetSize()
            try:
                after = project_camera(before, parallel, aspect=max(width, 1) / max(height, 1),
                                       horizontal_angle=bool(self.camera.camera.GetUseHorizontalViewAngle()))
            except ValueError as exc:
                self.owner.report_status(str(exc))
                self.sync_projection()
                return False
        self.hybrid_projection.set_enabled(False)
        if after is not None:
            self.camera.restore(after)
            self.owner.report_status(self._tr('Orthographic view' if parallel else 'Perspective view'))
        self._remember_active_display()
        self.sync_projection()
        if (documents := getattr(self.owner, 'documents', None)) is not None:
            documents.refresh()
        return True

    def sync_display_menu(self):
        active = self._active_display_pane()
        local = self._tr('Applies to this view')
        if active is not None:
            title = active.title()
            label = self._tr('Model') if active == 'model' else self._tr(f'ViewCube face {title}')
            local = self._tr('Applies to the active view: {view}').format(
                view=title if label == f'ViewCube face {title}' else label)
        self.style_menu.menuAction().setToolTip(local)
        self.projection_menu.menuAction().setToolTip(local)
        for menu in (self.environment.menu, self.graphics.preset_menu, self.graphics.effects_menu, self.visibility_menu):
            menu.menuAction().setToolTip(self._tr('Applies to all views'))
        self.sync_visual_style()
        self.sync_projection()
        self._sync_environment_commands()
        self.component_colors_action.setEnabled(self._camera_commands_allowed() and not self.owner.action_manager.interaction_locked)

    def toggle_component_color_cycling(self):
        return self.set_component_color_cycling(not self.component_colors_action.isChecked())

    def set_component_color_cycling(self, enabled, *, restore=False):
        browser = self.owner.model_browser
        if not restore and (not self._camera_commands_allowed() or self.owner.action_manager.interaction_locked):
            enabled = getattr(browser, 'component_color_cycling', False)
        with QtCore.QSignalBlocker(self.component_colors_action):
            self.component_colors_action.setChecked(enabled)
        self.component_colors_action.setIconVisibleInMenu(not enabled)
        changed = browser.set_component_color_cycling(enabled)
        if changed and not restore:
            self.refresh_display()
        return changed

    def sync_visual_style(self):
        self.sync_display_actions()
        self.dim_edges_action.setEnabled(self._camera_commands_allowed())

    def sync_display_actions(self):
        for key, action in self.style_actions.items():
            with QtCore.QSignalBlocker(action):
                action.setChecked(key == self.display)
        show_current_icon(self.style_menu, self.style_actions.values())
        self.active_style_menu.setIcon(self.style_menu.icon())

    def set_display(self, style, *, remember=True):
        self.display = style
        if remember:
            self._remember_active_display()
        self.sync_display_actions()
        self.refresh_display()
        if remember and (documents := getattr(self.owner, 'documents', None)) is not None:
            documents.refresh()

    def _hidden_edge_dimming(self):
        if self.edge_dimming_preview is not None:
            return self.edge_dimming_preview
        return getattr(self.owner, 'preferences', {}).get('hidden_edge_dimming', DEFAULT_EDGE_STRENGTH)

    def edit_hidden_edges(self):
        if not self._camera_commands_allowed():
            return False
        owner = self.owner
        dialog = HiddenEdgeDialog(self._hidden_edge_dimming(), owner.window)
        initial = self.display
        temporary = {'hidden': 'wireframe_hidden', 'wireframe': 'wireframe_hidden'}.get(initial, 'shaded_hidden')

        def preview(value):
            self.edge_dimming_preview = validate_hidden_edges(value)
            self.edge_style_preview = None if DISPLAY_STYLES[initial].hidden_edges else temporary
            self.refresh_display()

        dialog.preview.connect(preview)
        try:
            preview(dialog.value)
            if owner.panel_inputs.exec_dialog(dialog) != QtWidgets.QDialog.Accepted:
                return False
            owner.preferences['hidden_edge_dimming'] = dialog.value
            owner.settings.setValue('preferences/hidden_edge_dimming', dialog.value)
            return True
        finally:
            self.edge_dimming_preview = None
            self.edge_style_preview = None
            self.refresh_display()
            dialog.deleteLater()

    def _sync_inspection_opacity(self, actor, *, primary=False):
        operation = getattr(self.owner, 'active_operation_dialog', None)
        if getattr(operation, 'kind', None) == 'interference':
            operation.overlay.after_display_style(actor, primary=primary)

    def _show_edges(self, overlay, mode, part, actor, high_contrast, *, manage_depth_mask):
        visible = overlay.show(mode, part, actor, self.owner.model_browser.hidden_bodies,
                               high_contrast=high_contrast, hidden_dimming=self._hidden_edge_dimming(),
                               manage_depth_mask=manage_depth_mask)
        if not visible:
            return False

        # show() resets all three widths in logical pixels. VTK consumes
        # framebuffer pixels, including in inactive panes and hidden lines.
        viewport = self._viewport_scale.parent() if self._viewport_scale is not None else None
        ratio = viewport.devicePixelRatioF() if viewport is not None else 1.
        # A flat GL line can intersect both surfaces at a concave join and
        # disappear in patches. VTK's tube shader gives just the displayed
        # edge a rounded depth profile without changing the picker mesh.
        shaded = DISPLAY_STYLES[mode].faces
        overlay.line_actor.GetProperty().SetRenderLinesAsTubes(shaded)
        red, green, blue = overlay.renderer.GetBackground()
        edge_color = None
        # A dark environment can be selected in either interface theme.
        # Keep the existing bright wireframe and high-contrast choices.
        if shaded and not high_contrast and .2126 * red + .7152 * green + .0722 * blue < .45:
            palette = viewport.palette() if viewport is not None else QtWidgets.QApplication.palette()
            ink = min(palette.base().color(), palette.text().color(), key=QtGui.QColor.lightness)
            edge_color = ink.darker(125).getRgbF()[:3]
        for line in (overlay.line_actor, overlay.silhouette_actor, overlay.dimmed_actor):
            prop = line.GetProperty()
            if ratio > 1.:
                prop.SetLineWidth(prop.GetLineWidth() * ratio)
            if edge_color is not None:
                prop.SetColor(*edge_color)
        return True

    def refresh_model_style(self):
        plotter = self.owner.plotter
        actor = plotter.actors.get('main_part')
        browser = self.owner.model_browser
        mode = self.edge_style_preview or self.display
        style = DISPLAY_STYLES[mode]
        high_contrast = getattr(self.owner, 'theme_mode', None) == 'contrast'
        scene = self.viewport_scene
        quad = scene is not None and scene.layout == 'quad'
        if quad:
            # One owner manages triangle edge flags on the shared picker mesh.
            any_depth_mask = style.depth_mask or any(
                DISPLAY_STYLES[self.viewport_display.style(key, self.display)].depth_mask
                for key in scene.secondary)
            self.edge_overlay.configure_depth_mask(actor, any_depth_mask)
        linework = self._show_edges(self.edge_overlay, mode, self.owner.action_manager.current_part, actor,
                                    high_contrast, manage_depth_mask=not quad)
        apply_viewport_surface_style(actor, mode, linework=linework)
        self._sync_inspection_opacity(actor, primary=True)
        browser.set_appearance_display(style.faces)
        if hasattr(plotter.renderer, 'SetUseHiddenLineRemoval'):
            plotter.renderer.SetUseHiddenLineRemoval(style.depth_mask)
        if quad:
            scene.sync()
        self._render_secondary_styles(high_contrast)
        if (sections := getattr(self.owner, 'section_analysis', None)) is not None:
            sections.refresh(render=False)

    def refresh_display(self):
        self.hybrid_projection.queue()
        self.refresh_model_style()
        self.refresh_grid()
        self.owner.plotter.render()

    def _sync_environment_commands(self):
        show_current_icon(self.environment.menu, self.environment.actions.values())
        enabled = self._camera_commands_allowed()
        for action in self.environment.actions.values():
            action.setEnabled(enabled)
        self.ground_action.setEnabled(enabled)
        self.ground_shadow_action.setEnabled(enabled and self.ground_visible)
        self.ground_reflection_action.setEnabled(enabled and self.ground_visible)

    def set_ground_plane(self, visible, *, notify=True):
        self.ground_visible = bool(visible)
        with QtCore.QSignalBlocker(self.ground_action):
            self.ground_action.setChecked(self.ground_visible)
        self.ground_shadow_action.setEnabled(self.ground_visible and self._camera_commands_allowed())
        self.ground_reflection_action.setEnabled(self.ground_visible and self._camera_commands_allowed())
        if self.ground_visible and self.ground is None:
            self.ground = GroundPlane(self.owner, self)
            self.owner.action_manager.reflection_far_depth = self.ground.reflection_far_depth
        if self.ground is not None:
            self.ground.sync()
        if notify:
            self.owner.action_manager.refresh_camera_clipping()
            self.owner.plotter.render()
            if (documents := getattr(self.owner, 'documents', None)) is not None:
                documents.refresh()

    def set_ground_shadow(self, visible, *, notify=True):
        self.ground_shadow_visible = bool(visible)
        with QtCore.QSignalBlocker(self.ground_shadow_action):
            self.ground_shadow_action.setChecked(self.ground_shadow_visible)
        if self.ground is not None:
            self.ground.sync()
        if notify:
            self.owner.plotter.render()
            if (documents := getattr(self.owner, 'documents', None)) is not None:
                documents.refresh()

    def set_ground_reflection(self, visible, *, notify=True):
        self.ground_reflection_visible = bool(visible)
        with QtCore.QSignalBlocker(self.ground_reflection_action):
            self.ground_reflection_action.setChecked(self.ground_reflection_visible)
        if self.ground is not None:
            self.ground.sync()
        if notify:
            self.owner.action_manager.refresh_camera_clipping()
            self.owner.plotter.render()
            if (documents := getattr(self.owner, 'documents', None)) is not None:
                documents.refresh()

    def _environment_changed(self):
        self.refresh_display()
        if (documents := getattr(self.owner, 'documents', None)) is not None:
            documents.refresh()

    def set_theme_background(self, bottom, top):
        self.environment.set_theme(bottom, top)
        self.refresh_display()

    def grid_configuration(self, pane=None, *, preview=True):
        local = self.viewport_display.grid(pane) if pane is not None else None
        if preview and self.grid_preview is not None:
            slot = self.grid_preview_pane
            if (slot is not None and slot == pane) or (slot is None and local is None):
                return self.grid_preview_visible, self.grid_preview
        if local is not None:
            return local['visible'], local['settings']
        return self.grid, self.layout_grid

    def sync_pane_grid_menu(self):
        slot = self._active_display_pane()
        visible, _ = self.grid_configuration(slot, preview=False)
        self.pane_grid_action.setChecked(visible)
        self.reset_pane_grid_action.setEnabled(slot is not None and self.viewport_display.grid(slot) is not None
                                               and self._camera_commands_allowed())

    def _refresh_grid_document(self):
        self.refresh_grid()
        self.owner.plotter.render()
        if (tabs := getattr(self.owner, 'documents', None)) is not None:
            tabs.refresh()

    def set_pane_grid_visible(self, visible):
        slot = self._active_display_pane()
        if slot is None or not self._camera_commands_allowed():
            self.sync_pane_grid_menu()
            return False
        _, settings = self.grid_configuration(slot, preview=False)
        self.viewport_display.set_grid(slot, bool(visible), settings)
        self._refresh_grid_document()
        return True

    def reset_pane_grid(self):
        slot = self._active_display_pane()
        if slot is None or not self._camera_commands_allowed() or not self.viewport_display.clear_grid(slot):
            return False
        self._refresh_grid_document()
        return True

    def set_grid(self, visible):
        self.grid = visible
        self.refresh_grid()
        self.owner.plotter.render()

    def refresh_grid(self):
        self.grid_overlay.refresh()
        if self.viewport_scene is not None:
            for pane in self.viewport_scene.secondary.values():
                self._sync_secondary_grid(pane.renderer)

    def edit_grid_settings(self, *, local=False):
        if not self._camera_commands_allowed():
            return False
        slot = self._active_display_pane() if local else None
        if local and slot is None:
            return False
        owner = self.owner
        manager = owner.action_manager
        graph = manager.parametric_graph
        tabs = getattr(owner, 'documents', None)
        document = getattr(tabs, 'current', None)
        visible, settings = self.grid_configuration(slot, preview=False)
        previous = deepcopy(settings)
        unit = manager.document_units
        tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
        dialog = LayoutGridDialog(previous, unit, owner.window, planes=grid_reference_planes(graph), translate=tr,
                                  visible=visible if local else None)

        def current():
            return (owner.action_manager is manager and manager.parametric_graph is graph and
                    manager.document_units == unit and getattr(owner, 'documents', None) is tabs and
                    getattr(tabs, 'current', None) is document and
                    (not local or self._active_display_pane() == slot) and
                    self.grid_configuration(slot, preview=False) == (visible, previous))

        def preview(value):
            if current():
                self.grid_preview = value
                self.grid_preview_pane = slot
                self.grid_preview_visible = dialog.visibility.isChecked() if local else True
                self.refresh_grid()
                owner.plotter.render()

        dialog.preview_requested.connect(preview)
        try:
            dialog.send_preview()
            accepted = owner.panel_inputs.exec_dialog(dialog) == QtWidgets.QDialog.Accepted
            value = dialog.settings() if accepted else None
            requested_visibility = dialog.visibility.isChecked() if local else visible
        finally:
            self.grid_preview = None
            self.grid_preview_pane = None
            self.grid_preview_visible = True
            dialog.deleteLater()
            self.refresh_grid()
            owner.plotter.render()
        if not accepted:
            return False
        if not current() or not self._camera_commands_allowed():
            owner.report_status(tr('The document changed. Reopen Grid Settings.'))
            return False
        if (requested_visibility, value) == (visible, previous):
            return True
        if local:
            self.viewport_display.set_grid(slot, requested_visibility, value)
        else:
            self.layout_grid = value
        self._refresh_grid_document()
        return True

    def default_sketch_increment(self):
        return getattr(self.owner, 'preferences', {}).get('grid_step', 1.)

    def apply_sketch_increment(self, value):
        self.sketch_snap_mm = validate_snap_increment(value)
        chosen = self.default_sketch_increment() if value is None else self.sketch_snap_mm
        self.owner.action_manager.set_grid_step(self.grid_lock_mm if self.grid_lock_mm is not None else chosen)

    def edit_sketch_increment(self):
        owner = self.owner
        manager = owner.action_manager
        if (self.grid_lock_mm is not None or manager.interaction_locked or manager.selecting_sketch_plane
                or owner.panel_inputs.active_dialog is not None):
            return False
        dialog = SnapIncrementDialog(self.sketch_snap_mm, self.default_sketch_increment(), manager.document_units, owner.window)
        if owner.panel_inputs.exec_dialog(dialog) != QtWidgets.QDialog.Accepted:
            return False
        self.apply_sketch_increment(dialog.value())
        owner.update_tool_state()
        return True

    def center_on_selection(self):
        manager = self.owner.action_manager
        if manager.sketch_editing:
            return
        target = None
        shape = manager.current_part
        if len(manager.selected_vertices) == 1:
            target = next(iter(manager.selected_vertices))
        elif shape is not None and manager.selected_face_id >= 0:
            target = tuple(shape.faces()[manager.selected_face_id].center())
        if target is not None:
            self.owner.mouse_navigation.set_orbit_center(target)
            self.owner.report_status(self._tr('Orbit center set. Hold Shift and drag with the middle button.'))
        else:
            self.owner.report_status(self._tr('Select a vertex or face to set the orbit center.'))

    def _add_home_commands(self, menu):
        set_home = menu.addMenu('Set Current View as Home')
        fixed = set_home.addAction('Fixed Distance', lambda: self.set_home(False))
        fit = set_home.addAction('Fit to View', lambda: self.set_home(True))
        for action in (fixed, fit):
            action.setCheckable(True)
        reset = menu.addAction('Reset Home View', self.reset_home)
        return set_home, fixed, fit, reset

    def _sync_home_commands(self, commands):
        submenu, fixed, fit, reset = commands
        allowed = self._camera_commands_allowed()
        custom = self.camera.home_pose is not None
        submenu.setEnabled(allowed)
        fixed.setChecked(custom and not self.camera.home_fit)
        fit.setChecked(custom and self.camera.home_fit)
        reset.setEnabled(allowed and custom)

    def _sync_cube_menu(self):
        self.cube_menu.setAccessibleName(self._tr('ViewCube commands'))
        self.sync_projection()
        self._sync_home_commands(self.cube_home_options)
        allowed = self._camera_commands_allowed()
        self.cube_menu.actions()[0].setEnabled(allowed)
        translate = getattr(getattr(self.owner, 'shell_language', None), 'text', lambda text: text)
        for action, face in ((self.set_front_action, 'front'), (self.set_top_action, 'top')):
            picked = self._camera_front(face)
            action.setEnabled(allowed and picked is not None and not equivalent_cube_front(picked, self._current_front()))
            action.setToolTip(translate('Match the ViewCube to the current orthographic camera without moving geometry.'))
        self.reset_front_action.setEnabled(allowed and self._current_front() != 0)
        cube = self.owner.navigation_cube
        selected = None if cube.automatic_size else cube.configured_size
        for size, action in self.cube_sizes.items():
            action.setChecked(size == selected)

    def _current_front(self):
        return getattr(self.owner.action_manager, 'cube_front', 0)

    def _camera_front(self, align):
        manager = self.owner.action_manager
        if (animation := getattr(self.camera, 'animation', None)) is not None and animation.state() == QtCore.QAbstractAnimation.Running:
            return None
        return front_from_camera(self.owner.plotter.camera,
                                 getattr(manager, 'modeling_orientation', DEFAULT_MODELING_ORIENTATION), align=align)

    def set_current_view_as_front(self):
        return self._align_current_view('front', 'Current view is now Front.')

    def set_current_view_as_top(self):
        return self._align_current_view('top', 'Current view is now Top.')

    def _align_current_view(self, align, message):
        if not self._camera_commands_allowed():
            return False
        front = self._camera_front(align)
        if front is None or equivalent_cube_front(front, self._current_front()):
            return False
        return self._set_front(front, message)

    def reset_front_view(self):
        if not self._camera_commands_allowed() or not self._current_front():
            return False
        return self._set_front(0, 'Default ViewCube orientation restored.')

    def _set_front(self, front, message):
        self.camera.stop()
        self.owner.set_document_cube_front(front)
        translate = getattr(getattr(self.owner, 'shell_language', None), 'text', lambda text: text)
        self.owner.report_status(translate(message))
        if (documents := getattr(self.owner, 'documents', None)) is not None:
            documents.refresh()
        return True

    def set_cube_size(self, size):
        cube = self.owner.navigation_cube
        automatic = size is None
        fixed = cube.configured_size if automatic else size
        cube.set_cube_size(fixed, automatic=automatic)
        self.owner.preferences.update(cube_size=fixed, cube_auto=automatic)
        self.owner.settings.setValue('preferences/cube_size', fixed)
        self.owner.settings.setValue('preferences/cube_auto', automatic)

    def _sync_home_label(self):
        if cube := getattr(self.owner, 'navigation_cube', None):
            mode = ('Fit to View' if self.camera.home_fit else 'Fixed Distance') if self.camera.home_pose else None
            cube.set_home_label(mode)

    def go_home(self):
        if self._camera_commands_allowed():
            self.camera.home()

    def set_home(self, fit=False):
        if self._camera_commands_allowed():
            self.camera.home_pose = self.camera.snapshot()
            self.camera.home_fit = bool(fit)
            self._sync_home_label()
            self.owner.report_status(self._tr('Current camera saved as Home.'))

    def reset_home(self):
        if self._camera_commands_allowed():
            self.camera.home_pose = None
            self.camera.home_fit = False
            self._sync_home_label()

    def refresh_named_menu(self):
        menu = self.named_menu
        menu.clear()
        allowed = self._camera_commands_allowed()
        menu.addAction(self._tr('New Named View…'), self.save_view).setEnabled(allowed)
        rich = menu.addAction(self._tr('Save View with Display…'), lambda: self.save_view(with_display=True))
        rich.setObjectName('saveNamedDisplayView')
        rich.setEnabled(allowed)
        menu.addAction(self._tr('Manage Named Views…'), self.manage_views).setEnabled(allowed)
        if self.named:
            menu.addSeparator()
        for name in self.named:
            action = menu.addAction(name.replace('&', '&&'))
            action.setProperty('shellLiteralText', True)
            action.setEnabled(allowed)
            if 'view_state' in self.named[name]:
                action.setToolTip(self._tr('Restores the camera, visual style and document grid.'))
            action.triggered.connect(lambda _checked=False, name=name: self.apply_view(name))

    def _commit_named(self, draft):
        self.named = draft.data()
        self.owner.model_browser.set_named_views(self.named)
        if hasattr(self.owner, 'documents'):
            self.owner.documents.refresh()

    def named_view_display_snapshot(self):
        result = {'display': self.display, 'grid': self.grid, 'layout_grid': deepcopy(self.layout_grid),
                  'hybrid': self.hybrid_projection.enabled}
        if self.viewport_scene is not None and (views := self.viewport_scene.snapshot()):
            result['viewports'] = {**views, **self.viewport_display.snapshot()}
        return result

    def _named_view_context(self):
        owner = self.owner
        manager = owner.action_manager
        graph = getattr(manager, 'parametric_graph', None)
        tabs = getattr(owner, 'documents', None)
        document = getattr(tabs, 'current', None)
        named = self.named
        pane = self._active_display_pane()

        def current():
            return (owner.action_manager is manager and getattr(manager, 'parametric_graph', None) is graph
                    and getattr(owner, 'documents', None) is tabs and getattr(tabs, 'current', None) is document
                    and self.named is named and self._active_display_pane() == pane)

        return current

    def save_view(self, *, with_display=False):
        owner = self.owner
        if not self._camera_commands_allowed():
            return False
        current = self._named_view_context()
        camera = self.camera.snapshot()
        state = self.named_view_display_snapshot() if with_display else None
        title = 'Save View with Display' if with_display else 'New Named View'
        name, ok = owner.panel_inputs.getText(owner.window, self._tr(title), self._tr('View name'))
        if not ok:
            return False
        if not current() or not self._camera_commands_allowed():
            return False
        draft = NamedViewDraft(self.named)
        try:
            if existing := draft.matching_name(name):
                answer = QtWidgets.QMessageBox.question(owner.window, self._tr('Replace view'),
                    self._tr('Replace {name}?').format(name=existing),
                    QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No)
                if answer != QtWidgets.QMessageBox.Yes or not current():
                    return False
                if with_display:
                    draft.update(existing, camera, view_state=state)
                else:
                    draft.update(existing, camera)
            else:
                draft.add(name, camera, view_state=state)
        except ValueError as exc:
            owner.report_status(str(exc))
            return False
        self._commit_named(draft)
        return True

    def apply_view(self, name):
        if name not in self.named or not self._camera_commands_allowed():
            return False
        entry = self.named[name]
        state = entry.get('view_state')
        if state is None:
            self.camera.restore(entry, animated=True)
            return True
        layout = state.get('viewports')
        if layout is not None and self.viewport_scene is None:
            tr = getattr(getattr(self.owner, 'shell_language', None), 'text', str)
            self.owner.report_status(tr('Four-view layout is not available in this viewport.'))
            return False
        self.grid_preview = None
        self.grid_preview_pane = None
        self.grid_preview_visible = True
        self.layout_grid = deepcopy(state['layout_grid'])
        self.grid = state['grid']
        with QtCore.QSignalBlocker(self.grid_action):
            self.grid_action.setChecked(self.grid)
        self.display = state['display']
        self.hybrid_projection.set_enabled(state['hybrid'], update=False)
        if layout is not None:
            self.viewport_display.restore(layout, self.display, self.hybrid_projection.enabled)
            self.viewport_scene.restore(layout)
        else:
            self._remember_active_display()
            self.sync_display_actions()
            self.camera.restore(entry['camera'], animated=True)
            self.refresh_display()
            self.sync_projection()
        if (tabs := getattr(self.owner, 'documents', None)) is not None:
            tabs.refresh()
        return True

    def rename_view(self, old):
        if old not in self.named or not self._camera_commands_allowed():
            return False
        owner = self.owner
        name, ok = owner.panel_inputs.getText(owner.window, self._tr('Rename view'), self._tr('View name'), text=old)
        if not ok:
            return False
        draft = NamedViewDraft(self.named)
        try:
            draft.rename(old, name)
        except ValueError as exc:
            owner.report_status(str(exc))
            return False
        self._commit_named(draft)
        return True

    def update_view(self, name):
        if name not in self.named or not self._camera_commands_allowed():
            return False
        draft = NamedViewDraft(self.named)
        draft.update(name, self.camera.snapshot())
        self._commit_named(draft)
        return True

    def remove_view(self, name):
        if name not in self.named or not self._camera_commands_allowed():
            return False
        answer = QtWidgets.QMessageBox.question(self.owner.window, self._tr('Delete Named View'),
            self._tr('Delete {name}?').format(name=name),
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No)
        if answer != QtWidgets.QMessageBox.Yes:
            return False
        draft = NamedViewDraft(self.named)
        draft.remove([name])
        self._commit_named(draft)
        return True

    def manage_views(self):
        if not self._camera_commands_allowed():
            return False
        current = self._named_view_context()
        dialog = NamedViewsDialog(self.owner, self.named, self.camera,
                                  view_state=self.named_view_display_snapshot(), current=current)
        try:
            if self.owner.panel_inputs.exec_dialog(dialog) != QtWidgets.QDialog.Accepted or not current():
                return False
            self._commit_named(dialog.draft)
            return True
        finally:
            dialog.deleteLater()

    def snapshot(self):
        result = {'camera': self.camera.snapshot(), 'home': self.camera.home_pose, 'named': deepcopy(self.named),
                'display': self.display, 'expanded': self.owner.model_browser.expanded_groups(), 'grid': self.grid,
                'layout_grid': deepcopy(self.layout_grid),
                'timeline_groups': deepcopy(self.owner.timeline_groups), 'axes': self.axes_action.isChecked(),
                'sets': deepcopy(self.owner.selection_sets.sets)}
        if front := self._current_front():
            result['cube_front'] = front
        orientation = getattr(self.owner.action_manager, 'modeling_orientation', DEFAULT_MODELING_ORIENTATION)
        if orientation != DEFAULT_MODELING_ORIENTATION:
            result['modeling_orientation'] = orientation
        if hidden := self.owner.action_manager.object_visibility.hidden:
            result['hidden_categories'] = [key for key in CATEGORY_LABELS if key in hidden]
        if getattr(self, 'ground_visible', False):
            result['ground_plane'] = True
        if getattr(self, 'ground_shadow_visible', False):
            result['ground_shadow'] = True
        if getattr(self, 'ground_reflection_visible', False):
            result['ground_reflection'] = True
        if self.environment.current != 'theme':
            result['environment'] = self.environment.current
        if self.viewport_scene is not None and (views := self.viewport_scene.snapshot()):
            result['viewports'] = {**views, **self.viewport_display.snapshot()}
        if self.camera.home_pose and self.camera.home_fit:
            result['home_fit'] = True
        if self.hybrid_projection.enabled:
            result['projection'] = 'orthofaces'
        if faces := self.owner.model_browser.face_appearance_snapshot():
            result['face_appearances'] = faces
        if appearances := self.owner.model_browser.body_appearance_snapshot():
            result['body_appearances'] = appearances
        if opacities := getattr(self.owner.model_browser, 'component_opacity_snapshot', lambda: {})():
            result['component_opacities'] = opacities
        if origins := getattr(self.owner.model_browser, 'component_origin_snapshot', lambda: {})():
            result['component_origins'] = origins
        if (sections := getattr(self.owner, 'section_analysis', None)) is not None and (saved := sections.snapshot()):
            result['section_analyses'] = saved
        if (mass := getattr(self.owner, 'mass_analysis', None)) is not None and (saved := mass.snapshot()):
            result['mass_analyses'] = saved
        if (surface := getattr(self.owner, 'surface_analysis', None)) is not None and (saved := surface.snapshot()):
            result['surface_analyses'] = saved
        if (bodies := getattr(self.owner, 'surface_body_scene', None)) is not None and bodies.hidden:
            result['hidden_surface_bodies'] = sorted(bodies.hidden)
        if palette := self.owner.model_browser.appearance_palette_snapshot():
            result['appearance_palette'] = palette
        if (increment := self.owner.action_manager.move_increments) != DEFAULT_MOVE_INCREMENTS:
            result['move_increments'] = increment.copy()
        if self.grid_lock_mm is not None:
            result['grid_lock_mm'] = self.grid_lock_mm
        if self.sketch_snap_mm is not None:
            result['sketch_snap_mm'] = self.sketch_snap_mm
        return result

    def restore(self, data, *, restore_camera=True):
        settings = validate_document_view(data)
        self.hybrid_projection.set_enabled(False)
        self.named = settings.get('named', {})
        self.owner.timeline_groups = settings.get('timeline_groups', [])
        self.owner.selection_sets.sets = settings.get('sets', {})
        self.owner.selection_sets.refresh()
        self.camera.home_pose = settings.get('home')
        self.camera.home_fit = settings.get('home_fit', False)
        self._sync_home_label()
        self.owner.model_browser.set_named_views(self.named)
        self.owner.model_browser.restore_expansion(settings.get('expanded', []))
        self.owner.model_browser.set_body_appearances(settings.get('body_appearances', []), bind_legacy=True)
        if setter := getattr(self.owner.model_browser, 'set_component_opacities', None):
            setter(settings.get('component_opacities', {}))
        if setter := getattr(self.owner.model_browser, 'set_component_origin_visibility', None):
            setter(settings.get('component_origins', {}))
        self.owner.model_browser.set_face_appearances(settings.get('face_appearances', []))
        self.owner.model_browser.set_appearance_palette(settings.get('appearance_palette', []))
        self.grid_preview = None
        self.grid_preview_pane = None
        self.grid_preview_visible = True
        self.layout_grid = settings.get('layout_grid', validate_layout_grid(None))
        self.grid_lock_mm = settings.get('grid_lock_mm')
        self.apply_sketch_increment(settings.get('sketch_snap_mm'))
        self.sync_grid_lock_menu()
        self.owner.action_manager.move_increments = validate_move_increments(settings.get('move_increments'))
        self.sync_move_increment_action()
        self.environment.set(settings.get('environment', 'theme'), notify=False)
        self.set_ground_shadow(settings.get('ground_shadow', False), notify=False)
        self.set_ground_reflection(settings.get('ground_reflection', False), notify=False)
        self.set_ground_plane(settings.get('ground_plane', False), notify=False)
        self.set_display(settings.get('display', self.owner.default_display_style()), remember=False)
        self.grid_action.setChecked(settings.get('grid', False))
        self.refresh_grid()
        self.axes_action.setChecked(settings.get('axes', True))
        self.owner.action_manager.set_hidden_object_categories(settings.get('hidden_categories', []))
        self.sync_object_visibility()
        self.owner.plotter.render()
        if restore_camera and 'camera' in settings:
            self.camera.restore(settings['camera'])
        saved_viewports = settings.get('viewports', {})
        use_hybrid = settings.get('projection') == 'orthofaces'
        if saved_viewports:
            self.viewport_display.restore(saved_viewports, self.display, use_hybrid)
        else:
            self.viewport_display.clear()
        if self.viewport_scene is not None and (self.viewport_scene.layout != 'single' or saved_viewports):
            self.viewport_scene.restore(saved_viewports, restore_camera=restore_camera)
        if not saved_viewports or self.viewport_scene is None:
            self.hybrid_projection.set_enabled(use_hybrid)
        self.sync_projection()
        if self.ground is not None:
            self.ground.sync()
            self.owner.action_manager.refresh_camera_clipping()
            self.owner.plotter.render()
        if (sections := getattr(self.owner, 'section_analysis', None)) is not None:
            sections.restore(settings.get('section_analyses'))
        if (mass := getattr(self.owner, 'mass_analysis', None)) is not None:
            mass.restore(settings.get('mass_analyses'))
        if (surface := getattr(self.owner, 'surface_analysis', None)) is not None:
            surface.restore(settings.get('surface_analyses'))
        self.owner.apply_timeline_groups()
