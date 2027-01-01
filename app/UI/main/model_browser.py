"""Project tree and visibility controls."""

from contextlib import contextmanager
from collections import Counter
from copy import deepcopy
from html import escape

from PySide6 import QtCore, QtGui, QtWidgets
from build123d import GeomType
from UI.main.body_coloring import COLOR_ARRAY, BodyTopology, configure_body_coloring, set_body_coloring_enabled
from UI.main.browser_ui_menu import organize_menu, section, style_menu, surface_section
from UI.main.browser_ui_rows import VisibilityDelegate, draw_branches
from UI.main.browser_ui_text import browser_translator
from UI.main.finish_rendering import build_finish_layer, face_finish_keys, set_finish_texture
from UI.main.planar_pattern_layer import build_planar_pattern_layer
from UI.main.icons import chrome_icon, tool_icon
from UI.main.mesh_browser_groups import MeshBrowserGroups
from UI.main.workspace_controls import set_chrome_glyph
from UI.model.appearance_palette import validate_appearance_links, validate_appearance_palette
from UI.model.face_appearance import FaceAppearanceIndex, validate_face_appearances
from UI.model.object_visibility import project_object_category
from UI.model.body_appearance import (DEFAULT_BODY_OPACITY, bind_legacy_body_appearances, edit_body_appearances,
                                     resolve_body_styles, validate_body_appearances)
from UI.model.body_visibility import BodyDescriptions, describe_body, resolve_body_reference
from UI.model.visible_triangles import visible_triangles
from UI.model.snapshot import validate_display_name
from UI.model.component_graph import DETACHED_KIND, EXTERNAL_KIND, LINKED_KIND, component_projection
from UI.model.component_placement import MAX_POSITION_COMPONENTS, prepare_position_set
from UI.model.derive_solid import derived_label
from UI.model.derive_sketch import DERIVE_SKETCH_KIND
from UI.main.joint_symbols import JointSymbols
from UI.model.component_graph import MOTION_JOINT_KINDS, RIGID_JOINT_KIND
from UI.model.rigid_joint import MOTION_LINK_KIND
from UI.model.joint_origin import JOINT_DIRECTION, JOINT_ORIGIN_KINDS, live_joint_frame
from UI.model.sketch_dxf import DXF_SKETCH_KINDS
from UI.model.cylindrical_surface_offset import cylindrical_rectangle
from UI.model.restore_outer_trim import restorable_outer_trim_parent
from UI.model.split_projected_spline import SPLIT_PROJECTED_SPLINE_INNER, SPLIT_PROJECTED_SPLINE_KIND
from UI.model.trim_polynomial_spline_concave import CONCAVE_SPLINE_TRIM_KIND, can_trim_concave_stock
from UI.model.trim_polynomial_spline_conic import CONIC_SPLINE_TRIM_KIND
from UI.model.trim_polynomial_spline_polygon import TRIM_POLYNOMIAL_POLYGON_KIND, can_trim_polynomial_with_sketch
from UI.model.trim_extrusion_round_slot import TRIM_EXTRUSION_ROUND_SLOT_KIND, extrusion_round_slot_trim
from UI.model.surface_body import (BOUNDARY_PATCH_KIND, CONE_OFFSET_KIND, SPHERE_OFFSET_KIND, TORUS_OFFSET_KIND, TORUS_EXTEND_KIND, TORUS_SECTOR_KIND, CONE_EXTEND_KIND, SPHERE_EXTEND_KIND, CYLINDER_EXTEND_KIND, CYLINDER_OFFSET_KIND, EXTEND_OPPOSITE_SURFACE_KIND, EXTEND_HINGED_SURFACE_KIND, EXTEND_SURFACE_KIND, EXTRUDE_SURFACE_KIND, LOFT_SURFACE_KIND,
                                   OPEN_SHELL_STITCH_KIND, PLANAR_STITCH_KIND, POINT_PATCH_KIND, REVOLVE_SURFACE_KIND, SURFACE_KIND,
                                   SWEEP_ARC_SURFACE_KIND, SWEEP_SURFACE_KIND, TOLERANT_OPEN_SHELL_KIND, TRIM_SURFACE_KIND, SOLID_TRIM_SURFACE_KIND, TWO_POINT_PATCH_KIND, SewnSurfaceBody, rectangular_surface_edges)


_KEEP_APPEARANCE = object()


_SURFACE_EDIT_COMMANDS = {
    'form_plane': ('Edit Form Plane…', 'edit_form_plane'),
    'form_bridge': ('Edit Form Bridge…', 'edit_form_bridge'),
    'bezier_surface': ('Edit Bézier Surface…', 'edit_bezier'),
    'patch_rectangular_bezier_rail': ('Edit Rail Patch…', 'edit_rail_patch'),
    SURFACE_KIND: ('Edit Offset Surface…', 'edit'),
    'offset_freeform_surface': ('Edit Spline Offset…', 'edit'),
    'offset_polygonal_native_spline': ('Edit Polygonal Spline Offset…','edit'),
    CONE_OFFSET_KIND: ('Edit Conical Offset…', 'edit_cone_offset'),
    SPHERE_OFFSET_KIND: ('Edit Spherical Offset…', 'edit_sphere_offset'),
    TORUS_OFFSET_KIND: ('Edit Toroidal Offset…', 'edit_torus_offset'),
    TORUS_EXTEND_KIND: ('Edit Toroidal Extension…', 'edit_extend_torus'),
    TORUS_SECTOR_KIND: ('Edit Toroidal Sector…', 'edit_torus_sector'),
    CONE_EXTEND_KIND: ('Edit Conical Extension…', 'edit_extend_cylinder'),
    SPHERE_EXTEND_KIND: ('Edit Spherical Extension…', 'edit_extend_cylinder'),
    CYLINDER_EXTEND_KIND: ('Edit Cylindrical Extension…', 'edit_extend_cylinder'),
    CYLINDER_OFFSET_KIND: ('Edit Cylindrical Offset…', 'edit_cylinder_offset'),
    EXTRUDE_SURFACE_KIND: ('Edit Extrude Surface…', 'edit_extrude'),
    REVOLVE_SURFACE_KIND: ('Edit Revolve Surface…', 'edit_revolve'),
    SWEEP_SURFACE_KIND: ('Edit Sweep Surface…', 'edit_sweep'),
    SWEEP_ARC_SURFACE_KIND: ('Edit Circular Surface Sweep…', 'edit_arc_sweep'),
    LOFT_SURFACE_KIND: ('Edit Loft Surface…', 'edit_loft'),
    'ruled_surface_loft': ('Edit Ruled Surface Loft…', 'edit_ruled_loft'),
    BOUNDARY_PATCH_KIND: ('Replace Patch Boundary from Selected Edges', 'edit_boundary'),
    TRIM_EXTRUSION_ROUND_SLOT_KIND: ('Edit Round Slot on Extrusion…', 'edit_extrusion_round_slot'),
    SOLID_TRIM_SURFACE_KIND: ('Edit Surface Trim by Solid…', 'edit_trim_by_solid'),
    TRIM_SURFACE_KIND: ('Edit Planar Trim…', 'edit_trim'),
    TRIM_POLYNOMIAL_POLYGON_KIND: ('Edit Spline Sketch Trim…', 'edit_trim'),
    CONIC_SPLINE_TRIM_KIND: ('Edit Spline Conic Trim…', 'edit_trim'),
    CONCAVE_SPLINE_TRIM_KIND: ('Edit Concave Spline Trim…', 'edit_trim'),
    SPLIT_PROJECTED_SPLINE_KIND: ('Edit Spline Surface Split…', 'edit_projected_split'),
    SPLIT_PROJECTED_SPLINE_INNER: ('Edit Spline Surface Split…', 'edit_projected_split'),
    EXTEND_SURFACE_KIND: ('Edit Surface Extension…', 'edit_extend'),
    'adjust_native_polygon_spline_side': ('Edit Polygonal Spline Side…','edit_polygonal_spline_range'),
    'continue_polynomial_polygon_spline': ('Edit Polynomial Spline Continuation…','edit_polygonal_spline_range'),
    EXTEND_OPPOSITE_SURFACE_KIND: ('Edit Opposite Edge Extension…', 'edit_extend_opposite'),
    PLANAR_STITCH_KIND: ('Edit Planar Stitch…', 'edit_stitch'),
    OPEN_SHELL_STITCH_KIND: ('Edit Open Shell Stitch…', 'edit_sew'),
    EXTEND_HINGED_SURFACE_KIND: ('Edit Hinged Surface Extension…', 'edit_extend'),
    TOLERANT_OPEN_SHELL_KIND: ('Edit Tolerant Stitch…', 'edit_sew_tolerant'),
    POINT_PATCH_KIND: ('Edit Point Patch…', 'edit_point_patch'),
    TWO_POINT_PATCH_KIND: ('Edit Two-Point Patch…', 'edit_two_point_patch'),
}


class ModelBrowserPanel(QtWidgets.QFrame):
    width_changed = QtCore.Signal(int)

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName('modelBrowserPanel')
        self.user_width = 272
        self.drag_origin = None
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)
        self.title = QtWidgets.QToolButton(self)
        self.title.setObjectName('modelBrowserTitle')
        self.title.setText('Browser')
        title_font = self.title.font()
        title_font.setWeight(QtGui.QFont.DemiBold)
        self.title.setFont(title_font)
        self.title.setCheckable(True)
        self.title.setChecked(True)
        self.title.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.title.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.title.setAccessibleName('Expand or collapse project browser')
        self.title.setIconSize(QtCore.QSize(12, 12))
        header = self.header = QtWidgets.QFrame(self)
        header.setObjectName('modelBrowserHeader')
        header_layout = QtWidgets.QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 2, 0)
        header_layout.setSpacing(1)
        header_layout.addWidget(self.title, 1)
        self.search_toggle = self._header_button('Find in Browser', 'inspect')
        self.search_toggle.setCheckable(True)
        header_layout.addWidget(self.search_toggle)
        self.tree_menu_button = self._header_button('Browser options', 'view_options')
        self.tree_menu_button.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        header_layout.addWidget(self.tree_menu_button)
        layout.addWidget(header)
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText('Find in project')
        self.search.setAccessibleName('Filter project tree')
        self.clear_search = self.search.addAction(chrome_icon('close_panel', self.palette()),
                                                  QtWidgets.QLineEdit.TrailingPosition)
        self.clear_search.setToolTip('Clear search')
        self.clear_search.setVisible(False)
        self.clear_search.triggered.connect(self.search.clear)
        self.search.textChanged.connect(lambda value: self.clear_search.setVisible(bool(value)))
        self.search.hide()
        self.search.installEventFilter(self)
        layout.addWidget(self.search)
        self.tree = ModelBrowser(self)
        layout.addWidget(self.tree)
        self.empty_result = QtWidgets.QLabel('No matches', self)
        self.empty_result.setAlignment(QtCore.Qt.AlignCenter)
        self.empty_result.setMargin(6)
        self.empty_result.hide()
        layout.addWidget(self.empty_result)
        self.search.textChanged.connect(self.tree.filter_objects)
        self.search_toggle.toggled.connect(self._toggle_search)
        self.find_shortcut = QtGui.QShortcut(QtGui.QKeySequence.Find, self)
        self.find_shortcut.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
        self.find_shortcut.activated.connect(self.open_search)
        menu = QtWidgets.QMenu(self.tree_menu_button)
        self.find_action = menu.addAction('Find in Browser…', self.open_search)
        menu.addSeparator()
        self.expand_action = menu.addAction('Expand All', lambda: self._set_all_expanded(True))
        self.collapse_action = menu.addAction('Collapse All', lambda: self._set_all_expanded(False))
        style_menu(menu)
        self.tree_menu_button.setMenu(menu)
        self.title.toggled.connect(self._toggle_tree)
        self.tree.language_changed.connect(self._sync_labels)
        self._sync_title_icon()
        self.tree.itemExpanded.connect(self.reposition)
        self.tree.itemCollapsed.connect(self.reposition)
        self.tree.tree_changed.connect(self.reposition)
        parent.installEventFilter(self)
        self.resize_grip = QtWidgets.QFrame(self)
        self.resize_grip.setObjectName('browserResizeGrip')
        self.resize_grip.setCursor(QtCore.Qt.SizeHorCursor)
        self.resize_grip.setToolTip('Drag to resize the project browser')
        self.resize_grip.installEventFilter(self)
        self.reposition()

    def _sync_labels(self):
        text = self.tree._translate
        self.title.setText(text('Browser'))
        self.title.setAccessibleName(text('Expand or collapse project browser'))
        self.search.setPlaceholderText(text('Find in project'))
        self.search.setAccessibleName(text('Filter project tree'))
        self.clear_search.setToolTip(text('Clear search'))
        self.empty_result.setText(text('No matches'))
        self.resize_grip.setToolTip(text('Drag to resize the project browser'))
        for control, label in ((self.search_toggle, 'Find in Browser'), (self.tree_menu_button, 'Browser options')):
            control.setToolTip(text(label))
            control.setAccessibleName(text(label))
        self.find_action.setText(text('Find in Browser…'))
        self.expand_action.setText(text('Expand All'))
        self.collapse_action.setText(text('Collapse All'))

    def _header_button(self, name, glyph):
        button = QtWidgets.QToolButton(self)
        button.setObjectName('modelBrowserHeaderButton')
        set_chrome_glyph(button, glyph)
        button.setIconSize(QtCore.QSize(15, 15))
        button.setAccessibleName(name)
        button.setToolTip(name)
        button.setFocusPolicy(QtCore.Qt.StrongFocus)
        return button

    def open_search(self):
        self.title.setChecked(True)
        self.search_toggle.setChecked(True)
        self.search.setFocus()
        self.search.selectAll()

    def _toggle_search(self, enabled):
        if enabled:
            self.title.setChecked(True)
            self.search.show()
            self.search.setFocus()
        else:
            had_focus = self.search.hasFocus()
            self.search.clear()
            self.search.hide()
            if had_focus:
                self.tree.setFocus()
        self.reposition()

    def _set_all_expanded(self, expanded):
        self.title.setChecked(True)
        self.search_toggle.setChecked(False)
        with QtCore.QSignalBlocker(self.tree):
            if expanded:
                self.tree.expandAll()
            else:
                self.tree.collapseAll()
            self.tree.document.setExpanded(True)
        self.reposition()

    def reveal_object(self, key):
        key = tuple(key)
        item = self.tree.item_for_object_key(key) if len(key) == 2 else None
        if item is None:
            return False
        self.title.setChecked(True)
        self.search_toggle.setChecked(False)
        if self.tree.query:
            self.tree.filter_objects('')
        self.tree.document.setExpanded(True)
        parent = item.parent()
        while parent is not None:
            parent.setExpanded(True)
            parent = parent.parent()
        self.tree.setCurrentItem(item, 0, QtCore.QItemSelectionModel.NoUpdate)
        self.tree.mark_revealed(item)
        self.tree.scrollToItem(item, QtWidgets.QAbstractItemView.PositionAtCenter)
        return True

    def _sync_title_icon(self):
        icon = QtGui.QIcon()
        open_ = self.title.isChecked()
        color = self.palette().color(QtGui.QPalette.ButtonText)
        for size in (12, 24, 36):
            pixmap = QtGui.QPixmap(size, size)
            pixmap.fill(QtCore.Qt.transparent)
            with QtGui.QPainter(pixmap) as painter:
                painter.setRenderHint(QtGui.QPainter.Antialiasing)
                painter.scale(size / 12, size / 12)
                painter.setBrush(color)
                painter.setPen(QtCore.Qt.NoPen)
                for x in (1, 6):
                    points = [(x, 6), (x + 4, 3), (x + 4, 9)] if open_ else [
                        (x, 3), (x + 4, 6), (x, 9)]
                    painter.drawPolygon(QtGui.QPolygon([QtCore.QPoint(a, b) for a, b in points]))
            icon.addPixmap(pixmap)
        self.title.setIcon(icon)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.PaletteChange and hasattr(self, 'title'):
            self._sync_title_icon()
            if hasattr(self, 'clear_search'):
                self.clear_search.setIcon(chrome_icon('close_panel', self.palette()))
        if event.type() in (QtCore.QEvent.FontChange, QtCore.QEvent.StyleChange) and hasattr(self, 'resize_grip'):
            QtCore.QTimer.singleShot(0, self, self.reposition)

    def _toggle_tree(self, expanded):
        self._sync_title_icon()
        self.tree.setVisible(expanded)
        self.search.setVisible(expanded and self.search_toggle.isChecked())
        self.reposition()

    def eventFilter(self, watched, event):
        if (watched is getattr(self, 'search', None)
                and event.type() in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress)
                and event.key() == QtCore.Qt.Key_Escape):
            event.accept()
            if event.type() == QtCore.QEvent.KeyPress:
                self.search_toggle.setChecked(False)
            return True
        if watched is getattr(self, 'resize_grip', None):
            if event.type() == QtCore.QEvent.MouseButtonPress and event.button() == QtCore.Qt.LeftButton:
                self.drag_origin = event.globalPosition().x(), self.user_width
                return True
            if event.type() == QtCore.QEvent.MouseMove and self.drag_origin is not None:
                x, width = self.drag_origin
                self.user_width = max(190, min(580, round(width + event.globalPosition().x() - x)))
                self.reposition()
                return True
            if event.type() in (QtCore.QEvent.MouseButtonRelease, QtCore.QEvent.UngrabMouse) and self.drag_origin is not None:
                self.drag_origin = None
                self.width_changed.emit(self.user_width)
                return True
        if watched is self.parentWidget() and event.type() in (QtCore.QEvent.Resize, QtCore.QEvent.Show):
            self.reposition()
        return super().eventFilter(watched, event)

    def reposition(self, *_args):
        parent = self.parentWidget()
        margin = 10
        available_width = max(1, parent.width() - 2 * margin)
        preferred = self.user_width if self.title.isChecked() else max(152, self.header.sizeHint().width() + 4)
        width = min(preferred, max(1, min(available_width, parent.width() * 2 // 5)))
        height = self.header.sizeHint().height() + 2
        max_height = max(1, parent.height() - 2 * margin)
        empty = self.title.isChecked() and bool(self.tree.query.strip()) and all(
            group.isHidden() for group in self.tree.groups.values())
        self.empty_result.setVisible(empty)
        if self.title.isChecked():
            indent = max(10, min(14, width // 19))
            if self.tree.indentation() != indent:
                self.tree.setIndentation(indent)
            self.tree.doItemsLayout()
            height += self.tree.visible_rows_height(limit=max_height)
            if empty:
                height += self.empty_result.sizeHint().height()
            if self.search_toggle.isChecked():
                height += self.search.sizeHint().height()
            # With per-item scrolling the last visible row should fit in full.
            if height > max_height:
                row_height = self.tree.visualItemRect(self.tree.document).height()
                if 0 < row_height < max_height:
                    height = max_height - (max_height - height) % row_height
        self.setGeometry(margin, margin, width, min(height, max_height))
        if hasattr(self, 'resize_grip'):
            self.resize_grip.setGeometry(max(0, width - 5), 6, 5, max(1, self.height() - 12))
            self.resize_grip.setVisible(self.title.isChecked())
            self.resize_grip.raise_()
        self.raise_()


class ModelBrowser(QtWidgets.QTreeWidget):
    language_changed = QtCore.Signal()
    scene_selection_changed = QtCore.Signal()
    tree_changed = QtCore.Signal()
    command_requested = QtCore.Signal(str)
    object_command_requested = QtCore.Signal(str, object)
    mesh_visibility_requested = QtCore.Signal(str, bool)
    mesh_group_visibility_requested = QtCore.Signal(object, bool)
    surface_body_visibility_requested = QtCore.Signal(str, bool)
    GROUPS = (('Document Settings', 'view_options'), ('Named Views', 'folder'), ('Origin', 'folder'),
              ('Bodies', 'folder'), ('Components', 'folder'), ('Surface Bodies', 'folder'),
              ('Mesh Bodies', 'folder'), ('Sketches', 'folder'), ('Construction planes', 'folder'), ('Joint Origins', 'folder'), ('Relationships', 'folder'),
              ('Analysis', 'folder'), ('Selection Sets', 'folder'))
    OBJECT_ROLE = QtCore.Qt.UserRole + 2
    body_visibility_changed = QtCore.Signal()
    APPEARANCE_ROLE = QtCore.Qt.UserRole + 3
    OPACITY_ROLE = QtCore.Qt.UserRole + 4
    SECTION_ROLE = QtCore.Qt.UserRole + 5
    MASS_ROLE = QtCore.Qt.UserRole + 6
    SURFACE_ROLE = QtCore.Qt.UserRole + 7
    SKETCH_ANNOTATION_ROLE = QtCore.Qt.UserRole + 8
    COMPONENT_ROLE = QtCore.Qt.UserRole + 30
    COMPONENT_NAME_ROLE = QtCore.Qt.UserRole + 31
    COMPONENT_SWATCH_ROLE = QtCore.Qt.UserRole + 32
    DERIVE_SOURCE_ROLE = QtCore.Qt.UserRole + 33
    BODY_DROP_ROLE = QtCore.Qt.UserRole + 34
    COMPONENT_SKETCH_FOLDER = QtCore.Qt.UserRole + 35
    COMPONENT_DATUM_FOLDER = QtCore.Qt.UserRole + 36
    GENERATED_LABEL_ROLE = QtCore.Qt.UserRole + 37
    COMPONENT_DETAILS_ROLE = QtCore.Qt.UserRole + 38
    JOINT_HINT_ROLE = QtCore.Qt.UserRole + 39

    def __init__(self, parent=None):
        super().__init__(parent)
        self._translate = lambda text: text
        self.setObjectName('modelBrowser')
        self.setAccessibleName('Project model tree')
        self.setHeaderHidden(True)
        self.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.setUniformRowHeights(True)
        self.setIndentation(14)
        self.setIconSize(QtCore.QSize(17, 17))
        self.setMouseTracking(True)
        self.revealed_index = QtCore.QPersistentModelIndex()
        self.hover_eye_index = QtCore.QPersistentModelIndex()
        self.pressed_eye_index = QtCore.QPersistentModelIndex()
        self.eating_eye_release = False
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.setTextElideMode(QtCore.Qt.ElideMiddle)
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.setItemDelegate(VisibilityDelegate(self))
        self.document = QtWidgets.QTreeWidgetItem(self)
        self.document.setIcon(0, tool_icon('document'))
        self.set_document_name('Untitled model', 'Untitled model', unnamed=True)
        font = self.document.font(0)
        font.setBold(True)
        self.document.setFont(0, font)
        self.groups = {name: self._add_item(self.document, name, icon) for name, icon in self.GROUPS}
        self.design_type_row = self._add_item(self.groups['Document Settings'], 'Hybrid Design', 'document')
        self.design_type_row.setFlags(self.design_type_row.flags() & ~QtCore.Qt.ItemIsSelectable)
        self._builtin_commands = {}
        for name, command, icon in (('Toggle projection', 'projection', 'projection'),
                                    ('Named parameters…', 'parameters', 'view_options')):
            self._builtin_commands[name] = self._add_command('Document Settings', name, command, icon)
        for name in ('Isometric', 'Top', 'Bottom', 'Front', 'Back', 'Right', 'Left'):
            self._builtin_commands[name] = self._add_command('Named Views', name, name.lower(), 'view_menu')
        self.groups['Selection Sets'].setHidden(True)
        self.groups['Mesh Bodies'].setHidden(True)
        self._mesh_groups = MeshBrowserGroups(self)
        self.groups['Surface Bodies'].setHidden(True)
        self._surface_body_rows = ()
        self._surface_body_items = {}
        self.groups['Components'].setHidden(True)
        self.groups['Joint Origins'].setHidden(True)
        self.joint_group = self._add_item(self.groups['Relationships'], 'Joints', 'folder')
        self.joint_group.setFlags(self.joint_group.flags() & ~QtCore.Qt.ItemIsSelectable)
        self.joint_group.setExpanded(True)
        self.motion_link_group = self._add_item(self.groups['Relationships'], 'Motion Links', 'folder')
        self.motion_link_group.setFlags(self.motion_link_group.flags() & ~QtCore.Qt.ItemIsSelectable)
        self.motion_link_group.setExpanded(True)
        self.tangent_group = self._add_item(self.groups['Relationships'], 'Tangent Relationships', 'folder')
        self.tangent_group.setFlags(self.tangent_group.flags() & ~QtCore.Qt.ItemIsSelectable)
        self.tangent_group.setExpanded(True)
        self.groups['Relationships'].setHidden(True)
        self.joint_symbols = JointSymbols()
        self._section_rows = {}
        self._mass_rows = {}
        self._surface_rows = {}
        self.groups['Analysis'].setHidden(True)
        self.document.setExpanded(True)
        self.manager = None
        self.body_ownership_drag = None
        self.component_swatches_enabled = False
        self.component_color_cycling = False
        self._component_opacities = {}
        self._component_origin_visibility = {}
        self._component_origins_suspended = False
        from UI.main.component_origin_scene import ComponentOriginScene

        self.component_origin_scene = ComponentOriginScene()
        self.suspend_component_colors = False
        self._presented_component_colors = {}
        self._presented_material_colors = {}
        self._appearance_graph = None
        self.object_rows = {}
        self.sketch_annotation_rows = {}
        self._annotation_feature = None
        self._fully_constrained_icon = None
        self._annotation_signature = None
        self._annotation_groups = {}
        self._draft_sketch = None
        self._annotation_expanded = {}
        self._hovered_annotation = None
        self.query = ''
        self.unfiltered_expansion = None
        self._manually_hidden_bodies = set()
        self.hidden_components = set()
        self._component_hidden_bodies = set()
        self.hidden_body_refs = []
        self.hidden_body_ids = []
        self.body_labels = []
        self.origin_labels = {}
        self._body_actor = None
        self._body_mesh = self._body_display_mesh = None
        self._last_visibility_mesh = None
        self._visibility_mappers = None
        self.appearance_finish_texture = None
        self.appearance_albedo_texture = None
        self.appearance_pattern_warning = None
        self._body_appearances = []
        self._appearance_palette = []
        self._appearance_preview = None
        self._face_appearances = []
        self._face_appearance_preview = None
        self._face_appearance_index = None
        self.body_target_picker = None
        self.appearance_removal_review = None
        self._colored_actor = None
        self._body_topology = None
        self._body_id_cache = None
        self._body_description_cache = None
        self._appearance_display_enabled = True
        self._rendered_body_colors = {}
        self._rendered_body_opacities = {}
        self._sync_design_type_row()
        self.filter_objects('')
        self.itemChanged.connect(self._visibility_changed)
        self.itemSelectionChanged.connect(self._select_in_scene)
        self.itemDoubleClicked.connect(self._run_command)
        self.customContextMenuRequested.connect(self._show_object_menu)

    def set_language(self, translate):
        self._translate = translate = browser_translator(translate)
        self.language_changed.emit()
        self.setAccessibleName(translate('Project model tree'))
        with QtCore.QSignalBlocker(self):
            self._sync_design_type_row()
            self._sync_document_name()
            self._sync_annotation_labels()
            for name, group in (self.groups | self._builtin_commands).items():
                group.setText(0, translate(name))
                group.setToolTip(0, translate(name))
            self.joint_group.setText(0, translate('Joints'))
            self.joint_group.setToolTip(0, translate('Joints'))
            self.motion_link_group.setText(0, translate('Motion Links'))
            self.motion_link_group.setToolTip(0, translate('Motion Links'))
            self.tangent_group.setText(0, translate('Tangent Relationships'))
            self.tangent_group.setToolTip(0, translate('Tangent Relationships'))
            self._mesh_groups.set_language()
            pose_status = self._component_pose_status() if self.groups['Components'].childCount() else None
            for row in self.component_rows():
                self._translate_component_row(row, pose_status)
                if (folder := self._component_body_folder(row)) is not None:
                    folder.setText(0, translate('Bodies'))
                    folder.setToolTip(0, translate('Bodies'))
                if (origin := self._component_origin_folder(row)) is not None:
                    self._translate_origin_folder(origin)
                if (sketches := self._component_sketch_folder(row)) is not None:
                    sketches.setText(0, translate('Sketches'))
                    sketches.setToolTip(0, translate('Sketches'))
                if (construction:=self._component_datum_folder(row)) is not None:
                    construction.setText(0,translate('Construction planes'))
                    construction.setToolTip(0,translate('Construction planes'))
            for (kind, index), row in self.object_rows.items():
                if label := row.data(0, self.GENERATED_LABEL_ROLE):
                    self._set_generated_label(row, *label)
                if kind == 'body':
                    self._sync_body_gate_hint(row, index)
                elif kind == 'sketch' and row.data(0, self.DERIVE_SOURCE_ROLE):
                    row.setToolTip(0, '<qt>' + escape(self._derive_hint(row)) + '</qt>')
                elif kind == 'sketch' and row.data(0, QtCore.Qt.AccessibleDescriptionRole):
                    self._set_constraint_status(row, True)
                elif kind == 'datum' and (parts := row.data(0, self.JOINT_HINT_ROLE)):
                    row.setToolTip(0, ' · '.join(map(translate, parts)))
        self.filter_objects(self.query)

    def _component_pose_status(self):
        from UI.model.component_ground import active_grounds
        from UI.model.component_pin import active_pins

        graph = getattr(self.manager, 'parametric_graph', None)
        if graph is None:
            return set(), set()
        steps = graph.features
        return (set(active_pins(steps, graph.results)),
                {record.child_occurrence for record in active_grounds(steps, graph.results).values()})

    def _translate_component_row(self, row, pose_status=None):
        occurrence, _ = row.data(0, self.COMPONENT_ROLE)
        name = row.data(0, self.COMPONENT_NAME_ROLE)
        pins, grounded = self._component_pose_status() if pose_status is None else pose_status
        if occurrence in grounded:
            name = self._translate('{name} · Grounded to Parent').format(name=name)
        if occurrence in pins:
            name = self._translate('{name} · Pinned').format(name=name)
        active = getattr(self.manager, 'active_component_occurrence', None) == occurrence
        row.setText(0, self._translate('{name} · Active').format(name=name) if active else name)
        font = row.font(0)
        font.setBold(active)
        row.setFont(0, font)
        self._sync_component_eye(row)

    def visibility_editable(self):
        manager = self.manager
        return self.body_target_picker is None and (manager is None or not (
            manager.interaction_locked or manager.sketch_editing or manager.selecting_sketch_plane
            or manager.pending_sketch or manager.profile_selection_callback is not None))

    def _object_menu(self, item):
        mesh = item.data(0, QtCore.Qt.UserRole) if item is not None else None
        if isinstance(mesh, (tuple, list)) and len(mesh) == 2 and mesh[0] == 'surface_body':
            menu = QtWidgets.QMenu(self)
            entries = [('Stitch Two Faces into an Open Shell…', 'sew'),
                       ('Stitch Planar Surfaces as Copy…', 'stitch'), ('Trim Planar Surface as Copy…', 'trim'),
                       ('Offset Surface…', 'offset'),
                       ('Untrim All Internal Holes…', 'untrim'),
                       ('Thicken…', 'thicken')]
            graph = self.manager.parametric_graph if self.manager is not None else None
            surface = graph.results.get(mesh[1]) if graph is not None else None
            face = getattr(surface, 'face', None)
            if face is not None and face.geom_type != GeomType.PLANE:
                entries = [(label, command) for label, command in entries if command != 'trim']
            if isinstance(surface, SewnSurfaceBody):
                entries = [('Inspect Open Shell…', 'inspect_shell')]
                from UI.model.form_bridge_chain import FORM_BRIDGE_CHAIN_KIND

                if surface.operation == FORM_BRIDGE_CHAIN_KIND:
                    entries[:0] = [('Select Shell Region…', 'select_region'),
                                   ('Copy Original Form Charts…', 'copy_form_charts'),
                                   ('Copy Form Chain Shell…', 'copy_form_shell')]
                from UI.model.hinged_surface_extension import hinged_surface_choices
                try:
                    hinged_surface_choices(surface)
                except (ValueError, RuntimeError):
                    pass
                else:
                    entries.insert(0, ('Extend Hinged Surface…', 'extend'))
                if surface.region_face_ids:
                    entries[:0] = [('Select Shell Region…', 'select_region'),
                                   ('Extract Shell Spans as Copies…', 'extract_spans')]
                if surface.axial_polygon is not None:
                    from UI.model.axial_surface_range import native_axial_range_source
                    from UI.model.axial_surface_offset import axial_offset_source
                    from UI.model.axial_surface_wall import axial_wall_family

                    try:
                        native_axial_range_source(surface)
                    except (ValueError, RuntimeError):
                        pass
                    else:
                        entries.insert(0, ('Adjust Extruded Shell Rims…', 'axial_range'))
                        if surface.operation == 'extend_axial_surface_shell':
                            entries.insert(0, ('Edit Shell Rim Adjustment…', 'edit_axial_range'))
                    try:
                        axial_offset_source(surface)
                    except (ValueError, RuntimeError):
                        pass
                    else:
                        entries.insert(0, ('Offset Extruded Shell…', 'axial_offset'))
                        if surface.operation == 'offset_axial_surface_shell':
                            entries.insert(0, ('Edit Shell Offset…', 'edit_axial_offset'))
                    try:
                        axial_wall_family(surface)
                    except (ValueError, RuntimeError):
                        pass
                    else:
                        entries.insert(0, ('Thicken Extruded Shell…', 'axial_wall'))
                if (not surface.region_face_ids and len(surface.source_ids) == 2
                      and surface.operation in (OPEN_SHELL_STITCH_KIND, TOLERANT_OPEN_SHELL_KIND, EXTEND_HINGED_SURFACE_KIND, 'surface_body_pattern')):
                    entries[:0] = [('Select Shell Region…', 'select_region'),
                                   ('Unstitch Faces as Copies…', 'unstitch')]
            elif face is not None and face.geom_type == GeomType.CYLINDER:
                try:
                    cylindrical_rectangle(face)
                except ValueError:
                    entries = []
                else:
                    entries = [('Offset Cylindrical Surface…', 'offset_cylinder'),
                               ('Extend Cylindrical Surface…', 'extend_cylinder'), ('Thicken…', 'thicken'),
                               ('Isocurve Analysis…', 'isocurve')]
            elif face is not None and face.geom_type == GeomType.TORUS:
                from UI.model.toroidal_surface_tools import toroidal_trim

                entries = []
                try:
                    trim = toroidal_trim(face)
                except (ValueError, RuntimeError):
                    pass
                else:
                    entries.extend([('Extract Toroidal Sector…', 'torus_sector'),
                                    ('Divide Toroidal Surface…', 'divide_torus'),
                                    ('Offset Toroidal Surface…', 'offset_torus'),
                                    ('Thicken…', 'thicken'), ('Isocurve Analysis…', 'isocurve')])
                    if trim.edge_sides:
                        entries.append(('Extend Toroidal Edges…', 'extend_torus'))
            elif face is not None and face.geom_type != GeomType.PLANE:
                entries = []
                if face.geom_type in (GeomType.BEZIER, GeomType.BSPLINE):
                    from UI.model.freeform_surface_offset import certified_offset_source

                    try:
                        certified_offset_source(face)
                    except (ValueError, RuntimeError):
                        from UI.model.polygonal_spline_offset import certified_polygonal_offset

                        try:
                            certified_polygonal_offset(face,preserve_holes=bool(face.inner_wires()))
                        except (ValueError,RuntimeError):
                            pass
                        else:
                            entries.append(('Offset Polygonal Spline Surface…','offset'))
                            from UI.model.polygonal_spline_thicken import certified_polygonal_wall

                            try:
                                certified_polygonal_wall(face,preserve_holes=bool(face.inner_wires()))
                            except (ValueError,RuntimeError):
                                pass
                            else:
                                entries.append(('Thicken…','thicken'))
                    else:
                        entries.extend([('Offset Spline Surface…', 'offset'), ('Thicken…', 'thicken')])
                if face.geom_type == GeomType.CONE:
                    entries.append(('Offset Conical Surface…', 'offset_cone'))
                if face.geom_type in (GeomType.CONE, GeomType.SPHERE):
                    from UI.model.round_surface_thicken import round_thicken_source

                    try:
                        round_thicken_source(surface)
                    except (ValueError, RuntimeError):
                        pass
                    else:
                        entries.append(('Thicken…', 'thicken'))
                    if face.geom_type == GeomType.SPHERE:
                        entries.append(('Offset Spherical Surface…', 'offset_sphere'))
                    from UI.model.conical_surface_extend import conical_extend_rims
                    from UI.model.spherical_surface_extend import spherical_extend_edges
                    choices, label = ((conical_extend_rims, 'Extend Conical Surface…') if face.geom_type == GeomType.CONE
                                      else (spherical_extend_edges, 'Extend Spherical Surface…'))
                    try:
                        choices(surface)
                    except (ValueError, RuntimeError):
                        pass
                    else:
                        entries.append((label, 'extend_cylinder'))
            elif face is not None:
                try:
                    rectangular_surface_edges(surface)
                except ValueError:
                    pass
                else:
                    entries[0:0] = [('Split Rectangular Surface by Strip…', 'split_trim'),
                                    ('Stitch Two Faces with Gap Tolerance…', 'sew_tolerant'),
                                    ('Stitch Six Rectangles into a Solid…', 'closed_stitch'),
                                    ('Patch Rectangle to Interior Point…', 'point_patch'),
                                    ('Patch Rectangle to Two Interior Points…', 'two_point_patch'),
                                    ('Extend Rectangular Surface…', 'extend'),
                                    ('Extend Two Opposite Edges…', 'extend_opposite'),
                                    ('Isocurve Analysis…', 'isocurve')]
            if face is not None and face.geom_type == GeomType.PLANE and graph is not None:
                if any(len(edges := wire.edges()) == 1 and edges[0].geom_type == GeomType.CIRCLE
                       and edges[0].is_closed for wire in face.inner_wires()):
                    entries.insert(0, ('Untrim Selected Circular Hole…', 'untrim_circular'))
                step = next((item for item in graph.features if item.id == mesh[1]), None)
                if step is not None:
                    try:
                        restorable_outer_trim_parent(step)
                    except ValueError:
                        pass
                    else:
                        entries.insert(0, ('Restore Outer Trim as Copy…', 'restore_outer_trim'))
            if face is not None and face.geom_type in (GeomType.BEZIER,GeomType.BSPLINE,GeomType.EXTRUSION,GeomType.REVOLUTION):
                from UI.model.parametric_surface_extension import is_generated_surface,parametric_trim_edges,parametric_extension_edges
                native=is_generated_surface(surface)
                preserve=not native and bool(face.inner_wires())
                from UI.model.restore_spline_domain import can_restore_spline_domain
                from UI.model.restore_polygonal_spline_domain import can_restore_polygonal_domain
                from UI.model.restore_projected_spline_trim import can_restore_projected_parent

                step = next((item for item in graph.features if item.id == mesh[1]), None) if graph is not None else None
                if (can_restore_projected_parent(step, graph) or can_restore_spline_domain(surface)
                        or can_restore_polygonal_domain(surface)):
                    entries.insert(0, ('Restore Outer Trim as Copy…', 'restore_outer_trim'))
                if not native:
                    from UI.model.polygonal_spline_range import polygonal_spline_sides

                    try:
                        polygon_sides=polygonal_spline_sides(surface,preserve_holes=preserve)
                    except (ValueError,RuntimeError):
                        pass
                    else:
                        if any(max(side.inward_mm,side.outward_mm)>1.e-5 for side in polygon_sides):
                            entries.append(('Adjust Polygonal Spline Side…','polygonal_spline_range'))
                    if face.geom_type in (GeomType.BEZIER, GeomType.BSPLINE):
                        if (can_trim_polynomial_with_sketch(surface, preserve_holes=preserve)
                                or can_trim_concave_stock(surface, preserve_holes=preserve)):
                            label = ('Trim Spline Surface, Keep Existing Holes…' if preserve else
                                     'Trim Spline Surface with Sketch…')
                            entries.append((label, 'trim'))
                            entries.append(('Split Spline Surface with Sketch…', 'projected_split'))
                    if face.geom_type in (GeomType.BEZIER, GeomType.BSPLINE) and not preserve:
                        from UI.model.bezier_polygon_continuation import bezier_continuation_sides

                        try:
                            continuations=bezier_continuation_sides(surface,bspline=face.geom_type==GeomType.BSPLINE)
                        except (ValueError,RuntimeError):
                            pass
                        else:
                            if continuations:
                                label=('Continue B-spline Trim Side…' if face.geom_type==GeomType.BSPLINE
                                       else 'Continue Bézier Trim Side…')
                                entries.append((label,'bezier_continuation'))
                if not any(key=='isocurve' for _,key in entries):
                    entries.append(('Isocurve Analysis…','isocurve'))
                try:
                    parametric_trim_edges(surface,generated=native,preserve_holes=preserve)
                except (ValueError,RuntimeError):
                    pass
                else:
                    entries.append(('Trim Native Surface Range…' if native else 'Trim Spline Range…','trim_parametric_range'))
                    try:
                        parametric_extension_edges(surface,generated=native,preserve_holes=preserve)
                    except (ValueError,RuntimeError):
                        pass
                    else:
                        entries.append(('Extend Native Surface Trim Edge…' if native else 'Extend Spline Trim Edge…','extend_parametric_range'))
            if face is not None and face.geom_type == GeomType.EXTRUSION and not face.inner_wires():
                try:
                    extrusion_round_slot_trim(surface)
                except (ValueError,RuntimeError):
                    pass
                else:
                    entries.append(('Round Slot on Extrusion…','trim_extrusion_round_slot'))
            if face is not None and face.geom_type in (GeomType.PLANE, GeomType.CONE, GeomType.SPHERE, GeomType.TORUS):
                if not any(key == 'isocurve' for _, key in entries):
                    entries.append(('Isocurve Analysis…', 'isocurve'))
            if face is not None and graph is not None:
                from UI.model.triangular_patch import TRIANGULAR_PATCH_BOUNDARY

                source_step = next((step for step in graph.features if step.id == mesh[1]),None)
                if (source_step is not None and source_step.kind == 'patch_boundary_surface'
                        and source_step.parameters.get(TRIANGULAR_PATCH_BOUNDARY) is True):
                    entries.extend([('Patch Triangle to Interior Point…','point_patch'),
                                    ('Patch Triangle to Two Interior Points…','two_point_patch'),
                                    ('Patch Triangle to Interior Rail…','rail_patch')])
                if graph.latest_solid is not None:
                    entries.append(('Trim Surface with Solid…', 'trim_by_solid'))
                if face.inner_wires():
                    entries.append(('Untrim Selected Inner Boundary…', 'untrim_internal_loop'))
                    if len(face.inner_wires())>=2:
                        entries.append(('Untrim Selected Inner Boundaries…','untrim_internal_loops'))
            if face is not None or isinstance(surface, SewnSurfaceBody):
                entries.append(('Surface Body Pattern…', 'rect_pattern'))
            if face is not None:
                entries.append(('Mirror Surface Body…', 'mirror_surface'))
                if surface.operation == 'surface_body_mirror':
                    entries.insert(0, ('Edit Mirrored Surface…', 'edit_mirror_surface'))
            if edit := _SURFACE_EDIT_COMMANDS.get(self.surface_operation(mesh[1])):
                entries.insert(0, edit)
            for label, verb in entries:
                action = menu.addAction(self._translate(label))
                section(action, surface_section(verb))
                action.setEnabled(self.visibility_editable())
                action.triggered.connect(lambda _checked=False, key=verb: self.command_requested.emit(
                    f'surface_body_{key}:{mesh[1]}'))
            return menu
        if isinstance(mesh, (tuple, list)) and len(mesh) == 2 and mesh[0] == 'mesh':
            menu = QtWidgets.QMenu(self)
            properties = menu.addAction(tool_icon('inspect_body'), self._translate('Mesh Properties…'))
            properties.setEnabled(self.visibility_editable())
            properties.triggered.connect(lambda: self.command_requested.emit(f'mesh_properties:{mesh[1]}'))
            move = menu.addAction(self._translate('Move Mesh to Component…'))
            move.setEnabled(self.visibility_editable())
            move.triggered.connect(lambda: self.command_requested.emit(f'mesh_move_owner:{mesh[1]}'))
            repair = menu.addAction(self._translate('Repair Mesh as Copy…'))
            repair.setEnabled(self.visibility_editable())
            repair.triggered.connect(lambda: self.command_requested.emit(f'mesh_repair_copy:{mesh[1]}'))
            for verb, label in (('rename', 'Rename Mesh…'), ('duplicate', 'Duplicate Mesh'), ('remove', 'Remove Mesh…')):
                action = menu.addAction(self._translate(label))
                if verb == 'remove':
                    section(action, 'destructive')
                action.setEnabled(self.visibility_editable())
                action.triggered.connect(lambda _checked=False, action_name=verb: self.command_requested.emit(
                    f'mesh_collection:{action_name}:{mesh[1]}'))
            return menu
        if item is self.groups['Bodies']:
            from UI.main.components_from_bodies import can_create_components

            menu = QtWidgets.QMenu(self)
            action = menu.addAction(tool_icon('new_component'), self._translate('Create Components from Bodies'))
            action.setEnabled(self.visibility_editable() and can_create_components(self.manager, self, all_root=True))
            action.triggered.connect(lambda: self.command_requested.emit('components_from_root_bodies'))
            return menu
        key = item.data(0, self.OBJECT_ROLE) if item is not None else None
        if key is None or self.manager is None:
            return None
        key = tuple(key)
        kind = key[0]
        graph = self.manager.parametric_graph
        editable = self.visibility_editable()
        menu = QtWidgets.QMenu(self)

        def command(label, name, icon=None, available=True):
            label = self._translate(label)
            action = menu.addAction(tool_icon(icon), label) if icon else menu.addAction(label)
            if name in ('create_components_from_bodies', 'move_to_component'):
                section(action, 'Component ownership')
            elif name in ('appearance', 'physical_material'):
                section(action, 'Appearance and material')
            elif name in ('body_properties', 'focus', 'timeline'):
                section(action, 'properties')
            elif name in ('remove_from_model', 'delete'):
                section(action, 'destructive')
            action.setEnabled(editable and available)
            action.triggered.connect(lambda: self.object_command_requested.emit(name, key))
            return action

        if kind == 'tangent_relationship':
            feature = graph.feature_step(key[1]) if graph is not None else None
            if feature is None:
                menu.deleteLater()
                return None
            root = getattr(self.manager, 'active_component_occurrence', None) is None
            command('Show in Timeline', 'tangent_timeline')
            command('Edit Tangent Relationship', 'tangent_edit', available=root)
            command('Drive Tangent Relationship', 'tangent_drive',
                    available=root and not feature.suppressed and bool(feature.parameters.get('driver'))
                    and feature.id in graph.results)
            command('Unsuppress Tangency' if feature.suppressed else 'Suppress Tangency',
                    'tangent_suppress', available=root)
            return menu

        if kind == 'motion_link':
            feature = graph.feature_step(key[1]) if graph is not None else None
            if feature is None:
                menu.deleteLater()
                return None
            root = getattr(self.manager, 'active_component_occurrence', None) is None
            command('Show in Timeline', 'motion_link_timeline')
            command('Edit Motion Link…', 'motion_link_edit', available=root)
            command('Animate Linked Joints…', 'motion_link_animate',
                    available=root and not feature.suppressed and feature.id in graph.results)
            command('Unsuppress Motion Link' if feature.suppressed else 'Suppress Motion Link',
                    'motion_link_suppress', available=root)
            return menu

        if kind == 'joint':
            row = self.joint_symbols.rows.get(key[1])
            if row is None:
                menu.deleteLater()
                return None
            root = getattr(self.manager, 'active_component_occurrence', None) is None
            solved = row.state == 'solved'
            command('Show in Timeline', 'joint_timeline')
            command('Select Components', 'joint_select', available=bool(row.endpoints))
            if row.kind in MOTION_JOINT_KINDS or row.kind == RIGID_JOINT_KIND:
                command('Edit Joint…', 'joint_edit', available=solved and root)
            if row.kind in MOTION_JOINT_KINDS:
                command('Animate Joint…', 'joint_animate', available=solved and root)
            if row.kind == 'slider_joint_axis' and graph is not None and solved:
                from UI.model.slider_contact_drive import offers_slider_contact_drive

                if offers_slider_contact_drive(graph, graph.feature_step(key[1])):
                    contact = command('Drive Slider with Contacts…', 'joint_contact_drive',
                                      available=root)
                    contact.setObjectName('browserSliderContactDrive')
            command('Unsuppress Joint' if row.state == 'suppressed' else 'Suppress Joint',
                    'joint_suppress', available=root)
            return menu

        if kind in ('sketch', 'legacy_sketch'):
            feature = next((feat for feat in graph.features if feat.id == key[1]), None) if graph else None
            command('Edit Sketch', 'edit_sketch', 'sketch', feature is not None and feature.id in graph.results
                    and feature.kind in ('planar_sketch', 'rectangle_sketch', 'spatial_sketch'))
            from UI.model.lost_sketch_support import has_lost_sketch_support
            if feature is not None and feature.kind == 'planar_sketch' and (feature.id in graph.results or has_lost_sketch_support(graph,feature.id)):
                command('Redefine Sketch Plane…', 'redefine_sketch_plane')
            if feature is not None and feature.kind == DERIVE_SKETCH_KIND and feature.id in graph.results:
                for label, op, icon in (('Update Derived Sketch from File…', 'update', 'derive_sketch'),
                                        ('Break Derived Sketch Link…', 'detach', 'break_link')):
                    action = menu.addAction(tool_icon(icon), self._translate(label))
                    action.setEnabled(editable and self.manager.active_component_occurrence is None)
                    action.triggered.connect(lambda _checked=False, op=op, identity=feature.id:
                                             self.command_requested.emit(f'derive_sketch:{op}:{identity}'))
            if feature is not None and feature.kind in DXF_SKETCH_KINDS and feature.id in graph.results:
                command('Save As DXF…', 'save_sketch_dxf', 'export_dxf')
        command('Rename…', 'rename')
        if kind == 'datum' and graph is not None:
            datum = graph.feature_step(key[1])
            method = datum.parameters.get('method') if datum is not None else None
            if datum is not None and datum.id in graph.results and method == 'user_coordinate_system':
                command('Edit User Coordinate System', 'edit_user_frame', 'user_coordinate_system')
                command('Create Local X/Y/Z Axes', 'axes_from_user_frame')
            if datum is not None and datum.id in graph.results and method in (
                    'offset', 'offset_to_object', 'angle', 'native_angle_plane', 'tangent', 'native_tangent_plane',
                    'plane_along_path', 'point_along_path', 'point_along_closed_conic', 'plane_along_closed_conic',
                    'point_along_closed_spline', 'plane_along_closed_spline',
                    'point_along_closed_fit_loop', 'plane_along_closed_fit_loop',
                    'point_along_closed_sketch_chain', 'plane_along_closed_sketch_chain',
                    'point_along_closed_solid_chain', 'plane_along_closed_solid_chain'):
                command('Edit Feature', 'edit_construction_feature')
            if (datum is not None and datum.id in graph.results and method != 'user_coordinate_system'
                    and datum.kind in ('datum_plane', 'datum_axis')):
                resize = menu.addMenu(self._translate('Resize'))
                current = graph.datum_display_mode(datum.id)
                for mode, label in (('default', 'Default'), ('extended', 'Extended')):
                    size = resize.addAction(self._translate(label))
                    size.setCheckable(True)
                    size.setChecked(mode == current)
                    size.setEnabled(editable)
                    size.triggered.connect(lambda _checked=False, value=mode:
                                           self.object_command_requested.emit('datum_resize_' + value, key))
            origin_feature = next((entry for entry in graph.features if entry.id == key[1]
                                   and entry.kind in JOINT_ORIGIN_KINDS), None)
            if origin_feature is not None:
                available = live_joint_frame(graph, key[1]) is not None
                command('Edit Joint Origin Frame…', 'joint_origin_offsets', available=available)
                direction_editable = (available and graph.results[key[1]].body_x is None
                                      or not origin_feature.suppressed and JOINT_DIRECTION in origin_feature.parameters)
                command('Reorient X from Edge…', 'joint_origin_direction', available=direction_editable)
                command('Create Construction Plane…', 'joint_origin_plane', 'plane', available)
        if kind == 'body':
            from UI.main.components_from_bodies import can_create_components

            command('Create Components from Bodies', 'create_components_from_bodies',
                    'new_component', can_create_components(self.manager, self, key))
            command('Appearance…', 'appearance', 'appearance')
            selected = {row for row in self.selected_object_keys() if row[0] == 'body'}
            self._add_appearance_removal(menu, selected if key in selected else {key})
            direct_owner=self.manager.project_selection.component_index()[0].get(key[1])
            if direct_owner is not None:
                self._add_reviewed_selection_action(menu,'Select Owning Component',
                                                    [('component',direct_owner)])
            if component_projection(graph)[0]:
                command('Move to Component…', 'move_to_component', 'folder')
            command('Physical Material…', 'physical_material', 'physical_material',
                    self.manager.active_component_occurrence is None)
            command('Body Properties', 'body_properties', 'inspect_body')
            if graph is not None:
                ids = self._current_body_ids()
                linked = derived_label(graph, ids[key[1]]) if 0 <= key[1] < len(ids) else None
                if linked and linked[2]:
                    for label, op, icon in (('Update Derived Bodies from File…', 'update', 'derive_solid'),
                                            ('Break Derive Link…', 'detach', 'break_link')):
                        action = menu.addAction(tool_icon(icon), self._translate(label))
                        section(action, 'Derived geometry')
                        action.setEnabled(editable and self.manager.active_component_occurrence is None)
                        action.triggered.connect(lambda _checked=False, op=op, step=linked[1]:
                                                 self.command_requested.emit(f'derive:{op}:{step}'))
        if item.data(0, QtCore.Qt.CheckStateRole) is not None:
            shown = item.checkState(0) == QtCore.Qt.Checked
            menu.addSeparator()
            action = menu.addAction(self._translate('Hide' if shown else 'Show'))
            action.setEnabled(editable)
            action.triggered.connect(lambda: self._set_object_checked(key, not shown))
        if kind == 'body':
            self._add_opacity_menu(menu, key, editable)
            command('Isolate', 'isolate')
        if kind == 'body' or graph is not None and kind in ('sketch', 'datum'):
            menu.addSeparator()
            if kind == 'body':
                command('Find in Window', 'focus', 'fit')
            if graph is not None:
                command('Find in Timeline', 'timeline')
        if kind != 'origin':
            menu.addSeparator()
            if kind == 'body' and graph is not None:
                from UI.main.delete_objects import delete_object_reason
                from UI.main.remove_objects import can_remove_bodies, selected_root_bodies
                command('Remove', 'remove_from_model', 'delete_body',
                        can_remove_bodies(self.manager, self, key))
                try:
                    reason = delete_object_reason(self.manager, indices=selected_root_bodies(self, key))
                except ValueError as exc:
                    reason = str(exc)
                action = command('Delete…', 'delete', 'delete_body', not reason)
                action.setToolTip(self._translate(reason or 'Delete the original Timeline operations.'))
                menu.setToolTipsVisible(True)
            else:
                command('Delete…', 'delete', 'delete_body')
        return menu

    def _add_opacity_menu(self, menu, key, editable):
        options = QtWidgets.QMenu(self._translate('Opacity Control'), menu)
        menu.addMenu(options)
        options.setEnabled(editable)
        selected = [index for kind, index in self.selected_object_keys() if kind == key[0]]
        targets = set(selected) if key[1] in selected else {key[1]}
        read = self.component_opacity if key[0] == 'component' else self.body_opacity
        opacities = {read(index) for index in targets}
        group = QtGui.QActionGroup(options)
        group.setExclusive(True)
        for percent in (100, 90, 75, 50, 25, 10):
            action = options.addAction(f'{percent}%')
            group.addAction(action)
            action.setCheckable(True)
            action.setChecked(opacities == {percent})
            action.triggered.connect(lambda _checked=False, value=percent:
                                     self.object_command_requested.emit('opacity', (key, value)))
        options.addSeparator()
        action = options.addAction(self._translate('Custom Opacity…'))
        action.triggered.connect(lambda: self.object_command_requested.emit('opacity', (key, None)))

    def _context_menu(self, item):
        menu = (self._component_origin_projection_menu(item) or self._component_placement_menu(item) or self._modeling_mode_menu(item)
                or self._section_menu(item) or self._named_view_menu(item)
                or self._selection_set_menu(item) or self._object_menu(item))
        return organize_menu(menu, self._translate) if menu is not None else None

    def _show_object_menu(self, position):
        menu = self._context_menu(self.itemAt(position))
        if menu is not None:
            try:
                menu.exec(self.viewport().mapToGlobal(position))
            finally:
                menu.deleteLater()

    def _component_origin_projection_menu(self, item):
        manager = self.manager
        role = item.data(0, QtCore.Qt.UserRole) if item else None
        if (not role or role[0] != 'component_origin_part' or role[1][1] != 'point'
                or manager is None or not manager.sketch_editing):
            return None
        from UI.model.sketch_component_origin import origin_choices

        identity = role[1][0]
        key = manager.history_edit_id
        graph = manager.history_edit_graph if key is not None else manager.parametric_graph
        choices = origin_choices(graph, key, manager.active_component_occurrence)
        if sum(row[1] == identity for row in choices.values()) != 1:
            return None
        menu = QtWidgets.QMenu(self)
        for caption, command in (
                ('Project Component Origin…', 'project_component_origin'),
                ('Project Component Origin as Point…', 'project_independent_component_origin')):
            action = menu.addAction(self._translate(caption))
            action.triggered.connect(lambda _checked=False, cmd=command: self.command_requested.emit(f'{cmd}:{identity}'))
        return menu

    def _modeling_mode_menu(self,item):
        if item is not self.document or self.manager is None:
            return None
        graph=self.manager.parametric_graph
        if graph is None:
            return None
        from UI.model.direct_document_mode import direct_document_root,plan_direct_document

        menu=QtWidgets.QMenu(self)
        direct=direct_document_root(graph) is not None
        label='Change to Parametric Modeling Mode' if direct else 'Change to Direct Modeling Mode'
        action=menu.addAction(self._translate(label))
        action.setObjectName('changeDocumentModelingMode')
        action.triggered.connect(lambda _checked=False:self.command_requested.emit(
            'change_document_modeling_mode'))
        available=self.visibility_editable()
        if not direct:
            try:
                plan_direct_document(graph)
            except ValueError as exc:
                available=False
                action.setToolTip(self._translate(str(exc)))
        action.setEnabled(available)
        return menu

    def _add_position_set_action(self, menu, item, graph, editable):
        # Ctrl-select only occurrence rows. Mixing in a body or folder must
        # not silently position a different selection than the user reviewed.
        selected = self.selectedItems()
        if item not in selected or not 2 <= len(selected) <= MAX_POSITION_COMPONENTS:
            return
        roles = [row.data(0, self.COMPONENT_ROLE) for row in selected]
        if not all(roles):
            return
        occurrences = tuple(role[0] for role in roles)
        action = menu.addAction(self._translate('Position Selected Components…'),
                                lambda: self.command_requested.emit('position_components:' + ':'.join(occurrences)))
        section(action, 'Component placement')
        if editable and graph is not None:
            try:
                plan = prepare_position_set(graph, occurrences)
                editable = not any(self.hidden_bodies.intersection(member.indices) for member in plan.members)
            except ValueError as exc:
                action.setToolTip(self._translate(str(exc)))
                editable = False
        action.setEnabled(editable and graph is not None)

    def _add_rigid_position_action(self, menu, item, graph, editable):
        selected = self.selectedItems()
        rows = selected if item in selected else [item]
        roles = [row.data(0, self.COMPONENT_ROLE) for row in rows]
        if not 1 <= len(roles) <= MAX_POSITION_COMPONENTS or not all(roles):
            return
        occurrences = tuple(role[0] for role in roles)
        action = menu.addAction(self._translate('Position and Rotate…'),
                                lambda: self.command_requested.emit('orient_components:' + ':'.join(occurrences)))
        section(action, 'Component placement')
        if editable:
            try:
                plan = prepare_position_set(graph, occurrences, allow_single=True)
                editable = not any(self.hidden_bodies.intersection(member.indices) for member in plan.members)
            except ValueError as exc:
                action.setToolTip(self._translate(str(exc)))
                editable = False
        action.setEnabled(editable)

    def _add_appearance_removal(self, menu, keys):
        if self.visibility_editable() and self.appearance_removal_review is not None:
            if invoke := self.appearance_removal_review(keys):
                action = menu.addAction(tool_icon('appearance'), self._translate('Remove Appearance Override…'), invoke)
                section(action, 'Appearance and material')

    def _component_placement_menu(self, item):
        graph = self.manager.parametric_graph if self.manager is not None else None
        records, _ = component_projection(graph)
        if (item is self.document or item is self.groups['Components']) and records:
            menu = QtWidgets.QMenu(self)
            action = menu.addAction(self._translate('Activate Root'), lambda: self.command_requested.emit('activate_root'))
            action.setEnabled(self.visibility_editable() and getattr(self.manager, 'active_component_occurrence', None) is not None)
            paste = menu.addAction(self._translate('Paste Linked Component…'),
                                   lambda: self.command_requested.emit('paste_linked_component'))
            can_paste = self.visibility_editable() and getattr(self, 'component_clipboard_available', lambda: False)()
            paste.setEnabled(can_paste)
            independent = menu.addAction(self._translate('Paste New Component…'),
                                         lambda: self.command_requested.emit('paste_new_component'))
            independent.setEnabled(can_paste)
            return menu
        role = item.data(0, self.COMPONENT_ROLE) if item is not None else None
        if role is None:
            return None
        menu = QtWidgets.QMenu(self)
        active = getattr(self.manager, 'active_component_occurrence', None)
        activate = menu.addAction(self._translate('Activate Component'), lambda: self.command_requested.emit('activate_component:' + role[0]))
        shared = sum(record.definition.identity == role[1] for record in records.values()) > 1
        key = next((identity for identity, record in records.items() if record.occurrence.identity == role[0]), None)
        step = graph.feature_step(key) if key is not None else None
        linked = step is not None and step.kind == LINKED_KIND
        external = step is not None and step.kind == EXTERNAL_KIND
        detached = step is not None and step.kind == DETACHED_KIND
        from UI.model.component_graph import ASSEMBLY_JOINT_KINDS, descendant_components
        from UI.model.component_ground import active_grounds
        from UI.model.component_pin import active_pins

        pinned = role[0] in active_pins(graph.features, graph.results)
        grounded = key in active_grounds(graph.features, graph.results)
        if key is None:
            return None
        child = records[key].occurrence.owner_definition_id is not None
        has_children = bool(descendant_components(records, role[1]))
        direct=self.manager.project_selection.component_index()[1].get(role[0],())
        if direct:
            self._add_reviewed_selection_action(menu,'Select Direct Component Bodies',
                                                [('body',index) for index in sorted(direct)])
        if child:
            parent_id=records[key].occurrence.owner_definition_id
            parents=[record.occurrence.identity for record in records.values()
                     if record.definition.identity==parent_id]
            if len(parents)==1:
                self._add_reviewed_selection_action(menu,'Select Parent Component',
                                                    [('component',parents[0])])
        if step is not None and step.kind == 'component_create':
            new_child = menu.addAction(self._translate('New Child Component…'),
                                       lambda: self.command_requested.emit('new_child_component:' + role[0]))
            new_child.setEnabled(self.visibility_editable() and active is None and not shared and not pinned)
            if child:
                title = 'Unground From Parent' if grounded else 'Ground To Parent'
                command = 'unground_child:' if grounded else 'ground_child:'
            else:
                title = 'Unpin Component' if pinned else 'Pin Component'
                command = 'unpin_component:' if pinned else 'pin_component:'
            lock = menu.addAction(self._translate(title),
                                  lambda: self.command_requested.emit(command + role[0]))
            has_bodies = self._component_body_folder(item) is not None
            lock.setEnabled(self.visibility_editable() and active is None and not shared
                            and (child or not has_children and (pinned or has_bodies))
                            and not any(saved.kind in ASSEMBLY_JOINT_KINDS and saved.id in graph.results
                                        for saved in graph.features))
        activate.setEnabled(self.visibility_editable() and active != role[0] and not shared and not external)
        root = menu.addAction(self._translate('Activate Root'), lambda: self.command_requested.emit('activate_root'))
        root.setEnabled(self.visibility_editable() and active is not None)
        if active==role[0] and not shared and not external:
            local=menu.addAction(self._translate('New Component Construction…'),
                                 lambda:self.command_requested.emit('new_component_datum:'+role[0]))
            from UI.model.component_datum_scope import frame_for
            local.setEnabled(self.visibility_editable() and frame_for(graph,role[0]) is not None)
        self._add_opacity_menu(menu, ('component', role[0]), self.visibility_editable())
        menu.addSeparator()
        action = menu.addAction(self._translate('Translate Component…'),
                                lambda: self.command_requested.emit('translate_component:' + role[0]))
        section(action, 'Component placement')
        editable_bodies = (self.visibility_editable() and self._component_body_folder(item) is not None
                           and active is None)
        self._add_position_set_action(menu, item, graph, editable_bodies)
        self._add_rigid_position_action(menu, item, graph, editable_bodies and graph is not None)
        action.setEnabled(editable_bodies and not shared and not external and not detached and not pinned and not grounded)
        if step is not None and step.kind == 'component_create':
            pattern = menu.addAction(self._translate('Component Pattern…'),
                                     lambda: self.command_requested.emit('spatial_component_pattern:' + role[0]))
            section(pattern, 'Copy and pattern')
            pattern.setEnabled(editable_bodies and not child and not has_children)
        if linked:
            from UI.model.component_spatial_pattern import SPATIAL_PATTERN

            title = 'Edit Component Pattern…' if SPATIAL_PATTERN in step.parameters else 'Edit Linked Position…'
            edit = menu.addAction(self._translate(title),
                                  lambda: self.command_requested.emit('edit_linked_position:' + role[0]))
            section(edit, 'Component placement')
            edit.setEnabled(editable_bodies)
        if not child and not has_children and step is not None and step.kind == 'component_create':
            move_mesh = menu.addAction(self._translate('Position Mesh Component…'),
                lambda: self.command_requested.emit('position_mesh_component:' + role[0]))
            section(move_mesh, 'Component placement')
            move_mesh.setEnabled(self.visibility_editable() and active is None and not editable_bodies
                                 and not shared and not pinned and role[0] not in self.hidden_components
                                 and any(mesh.visible and mesh.attachment is not None
                                         and mesh.attachment.occurrence == role[0] for mesh in self._mesh_groups.meshes))
        project_copy = menu.addAction(
            self._translate('Save Component Copy As…'),
            lambda: self.command_requested.emit('save_component_project_copy:' + role[0]))
        section(project_copy, 'Copy and pattern')
        try:
            from UI.model.component_project_copy import component_copy_members
            component_copy_members(graph, role[0], self._mesh_groups.meshes)
            project_copy.setEnabled(self.visibility_editable() and active is None)
        except ValueError:
            project_copy.setEnabled(False)
        copy = menu.addAction(self._translate('Copy Component'),
                              lambda: self.command_requested.emit('copy_component:' + role[0]))
        section(copy, 'Copy and pattern')
        copy.setEnabled(editable_bodies and not external and not detached)
        if external:
            from UI.model.assembly_context import eligible_assembly_frames
            context_title = ('Create Assembly Context References…' if eligible_assembly_frames(graph, step.id)
                             else 'Create Assembly Context Point…')
            terminal = graph.features[-1].id == step.id and graph.latest_solid_id == step.id
            source_actions = [('Open External Source…', 'open'), ('Get Latest from File…', 'update')]
            source_settings = getattr(self, 'external_source_settings', None)
            if source_settings is not None:
                from UI.model.external_source_location import remembered_external_source
                if remembered_external_source(source_settings, step.parameters) is not None:
                    source_actions.extend([('Get Latest from Remembered Source…', 'get_latest'),
                                           ('Forget Remembered Source', 'forget_source')])
                source_actions.append(('Remember Local Source…', 'remember_source'))
            for caption, action_id in (
                *source_actions, ('Choose Saved Revision…', 'choose_revision'),
                ('Choose From Local Version History…', 'named_revision'),
                ('Replace External Component…', 'replace'),
                ('Break Link…', 'break_link'), ('Edit in Place…', 'edit_in_place'),
                ('Edit External Position…', 'position'),
                (context_title, 'create_context'),
                ('Refresh Assembly Context…', 'refresh_context'),
            ):
                action = menu.addAction(self._translate(caption))
                section(action, 'Assembly references' if action_id in ('create_context', 'refresh_context')
                        else 'External reference')
                action.setEnabled(self.visibility_editable() and active is None and
                                  (action_id not in ('edit_in_place', 'create_context', 'refresh_context') or terminal))
                if action_id=='replace' and not terminal:
                    action.setToolTip(self._translate('The new source must have identical native solid members to preserve later steps.'))
                action.triggered.connect(lambda _checked=False, cmd=action_id: self.command_requested.emit(
                    f'external_component:{cmd}:{role[0]}'))

        duplicate = menu.addAction(self._translate('Duplicate as New Component…'),
                                   lambda: self.command_requested.emit('duplicate_component:' + role[0]))
        section(duplicate, 'Copy and pattern')
        duplicate.setEnabled(editable_bodies)
        from UI.model.component_graph import COMPONENT_MIRROR_KIND

        mirror = menu.addAction(self._translate('Mirror Component'),
                                lambda: self.command_requested.emit('mirror_component:' + role[0]))
        section(mirror, 'Copy and pattern')
        mirror.setEnabled(editable_bodies and not shared and not external and
                          step is not None and step.kind != COMPONENT_MIRROR_KIND)
        if step is not None and step.kind == COMPONENT_MIRROR_KIND:
            edit_mirror = menu.addAction(self._translate('Edit Component Mirror'),
                                         lambda: self.command_requested.emit('edit_component_mirror:' + key))
            section(edit_mirror, 'Copy and pattern')
            edit_mirror.setEnabled(editable_bodies)
        menu.addSeparator()
        from UI.model.component_appearance import visible_component_appearance
        from UI.model.component_material import component_material_target

        appearance = menu.addAction(tool_icon('appearance'), self._translate('Appearance…'))
        section(appearance, 'Appearance and material')
        appearance.setEnabled(self.visibility_editable() and active in (None, role[0]) and
                              visible_component_appearance(graph, role[0], self.hidden_bodies) is not None)
        appearance.triggered.connect(lambda: self.command_requested.emit('component_appearance:' + role[0]))
        self._add_appearance_removal(menu, {('component', role[0])})
        material = menu.addAction(tool_icon('physical_material'), self._translate('Physical Material…'))
        section(material, 'Appearance and material')
        try:
            component_material_target(graph, role[0])
            material.setEnabled(self.visibility_editable() and active is None)
        except ValueError:
            material.setEnabled(False)
        material.triggered.connect(lambda: self.command_requested.emit('component_material:' + role[0]))
        properties = menu.addAction(tool_icon('inspect_body'), self._translate('Component Properties'))
        section(properties, 'properties')
        properties.setEnabled(self.visibility_editable())
        properties.triggered.connect(lambda: self.command_requested.emit('component_properties:' + role[0]))
        remove = menu.addAction(tool_icon('delete_body'), self._translate('Remove'))
        section(remove, 'destructive')
        remove.setEnabled(self.visibility_editable() and active is None and not shared and not external
                          and not has_children and not pinned and not grounded)
        remove.triggered.connect(lambda: self.command_requested.emit('remove_component:' + role[0]))
        from UI.main.delete_objects import delete_object_reason

        reason = delete_object_reason(self.manager, occurrence=role[0])
        delete = menu.addAction(tool_icon('delete_body'), self._translate('Delete…'))
        section(delete, 'destructive')
        delete.setEnabled(self.visibility_editable() and not reason)
        delete.setToolTip(self._translate(reason or 'Delete the original Timeline operations.'))
        delete.triggered.connect(lambda: self.command_requested.emit('delete_component_history:' + role[0]))
        menu.setToolTipsVisible(True)
        return menu

    def _section_menu(self, item):
        if item is None:
            return None
        if item is self.groups['Analysis']:
            actions = [('New Section Analysis…', 'new_section'), ('New Center of Mass…', 'new_mass'),
                       ('New Draft Analysis…', 'new_draft'), ('New Zebra Analysis…', 'new_zebra'),
                       ('New Environment Map Analysis…', 'new_environment'), ('New Curvature Map Analysis…', 'new_curvature'), ('New Curvature Comb Analysis…', 'new_comb')]
        elif key := item.data(0, self.SECTION_ROLE):
            shown = item.checkState(0) == QtCore.Qt.Checked
            actions = [('Hide' if shown else 'Show', 'section_toggle:' + key),
                       ('Edit…', 'section_edit:' + key), ('Rename…', 'section_rename:' + key),
                       ('Delete…', 'section_remove:' + key)]
        elif mass_key := item.data(0, self.MASS_ROLE):
            shown = item.checkState(0) == QtCore.Qt.Checked
            actions = [('Hide' if shown else 'Show', 'mass_toggle:' + mass_key),
                       ('Edit…', 'mass_edit:' + mass_key), ('Rename…', 'mass_rename:' + mass_key),
                       ('Delete…', 'mass_remove:' + mass_key)]
        elif surface_key := item.data(0, self.SURFACE_ROLE):
            shown = item.checkState(0) == QtCore.Qt.Checked
            actions = [('Hide' if shown else 'Show', 'surface_toggle:' + surface_key),
                       ('Edit…', 'surface_edit:' + surface_key), ('Rename…', 'surface_rename:' + surface_key),
                       ('Delete…', 'surface_remove:' + surface_key)]
        else:
            return None
        menu = QtWidgets.QMenu(self)
        manager = self.manager
        enabled = manager is not None and manager.current_part is not None and not (
            manager.interaction_locked or manager.sketch_editing or manager.selecting_sketch_plane)
        for label, command in actions:
            action = menu.addAction(self._translate(label))
            action.setEnabled(enabled)
            action.triggered.connect(lambda _checked=False, cmd=command: self.command_requested.emit(cmd))
        return menu

    def set_section_analyses(self, book, statuses=None):
        statuses = statuses or {}
        group = self.groups['Analysis']
        known = {entry.identity for entry in book.entries}
        with QtCore.QSignalBlocker(self):
            for identity in tuple(self._section_rows):
                if identity not in known:
                    group.removeChild(self._section_rows.pop(identity))
            for entry in book.entries:
                item = self._section_rows.get(entry.identity)
                if item is None:
                    item = self._add_item(group, entry.name, 'section_analysis')
                    self._section_rows[entry.identity] = item
                    item.setData(0, self.SECTION_ROLE, entry.identity)
                    item.setData(0, QtCore.Qt.UserRole + 1, 'section_edit:' + entry.identity)
                item.setText(0, entry.name)
                status = statuses.get(entry.identity, '')
                item.setToolTip(0, status)
                font = item.font(0)
                font.setItalic(bool(status))
                item.setFont(0, font)
                item.setCheckState(0, QtCore.Qt.Checked if book.active == entry.identity else QtCore.Qt.Unchecked)
            if book.active and group.childCount() == 1:
                group.setExpanded(True)
        self.filter_objects(self.query)

    def set_mass_analyses(self, book, statuses):
        group = self.groups['Analysis']
        known = {entry.identity for entry in book.entries}
        with QtCore.QSignalBlocker(self):
            was_empty = group.childCount() == 0
            for identity in self._mass_rows.keys() - known:
                group.removeChild(self._mass_rows.pop(identity))
            for entry in book.entries:
                item = self._mass_rows.get(entry.identity)
                if item is None:
                    item = self._add_item(group, entry.name, 'center_of_mass')
                    self._mass_rows[entry.identity] = item
                    item.setData(0, self.MASS_ROLE, entry.identity)
                    item.setData(0, QtCore.Qt.UserRole + 1, 'mass_edit:' + entry.identity)
                item.setText(0, entry.name)
                status = statuses.get(entry.identity, '')
                item.setToolTip(0, status)
                font = item.font(0)
                font.setItalic(bool(status))
                item.setFont(0, font)
                item.setCheckState(0, QtCore.Qt.Checked if entry.visible else QtCore.Qt.Unchecked)
            if was_empty and group.childCount():
                group.setExpanded(True)
        self.filter_objects(self.query)

    def set_surface_analyses(self, book, statuses):
        group = self.groups['Analysis']
        known = {entry.identity for entry in book.entries}
        with QtCore.QSignalBlocker(self):
            was_empty = group.childCount() == 0
            for identity in self._surface_rows.keys() - known:
                group.removeChild(self._surface_rows.pop(identity))
            for entry in book.entries:
                item = self._surface_rows.get(entry.identity)
                if item is None:
                    item = self._add_item(group, entry.name, entry.kind + '_analysis')
                    self._surface_rows[entry.identity] = item
                    item.setData(0, self.SURFACE_ROLE, entry.identity)
                    item.setData(0, QtCore.Qt.UserRole + 1, 'surface_edit:' + entry.identity)
                item.setText(0, entry.name)
                status = statuses.get(entry.identity, '')
                item.setToolTip(0, status)
                font = item.font(0)
                font.setItalic(bool(status))
                item.setFont(0, font)
                item.setCheckState(0, QtCore.Qt.Checked if entry.identity == book.active else QtCore.Qt.Unchecked)
            if was_empty and group.childCount():
                group.setExpanded(True)
        self.filter_objects(self.query)

    def _named_view_menu(self, item):
        if item is None:
            return None
        command = item.data(0, QtCore.Qt.UserRole + 1)
        if item is self.groups['Named Views']:
            actions = [('New Named View…', 'new_named_view'), ('Save View with Display…', 'named_view_with_display'),
                       ('Manage Named Views…', 'manage_named_views')]
        elif isinstance(command, str) and command.startswith('view:'):
            name = command.removeprefix('view:')
            actions = [('Activate View', command), ('Rename…', 'rename_view:' + name),
                       ('Update from Current View', 'update_view:' + name), ('Delete…', 'remove_view:' + name)]
        else:
            return None
        manager = self.manager
        editable = manager is not None and not (manager.interaction_locked or manager.sketch_editing
                                                 or manager.selecting_sketch_plane or manager.pending_sketch)
        menu = QtWidgets.QMenu(self)
        for label, identity in actions:
            action = menu.addAction(self._translate(label))
            action.setEnabled(editable)
            action.triggered.connect(lambda _checked=False, identity=identity: self.command_requested.emit(identity))
        return menu

    def enable_body_ownership_drag(self, *, allowed, commit):
        from UI.main.body_ownership_drag import BodyOwnershipDrag

        self.body_ownership_drag = BodyOwnershipDrag(self, allowed, commit)
        self.setDragDropMode(QtWidgets.QAbstractItemView.DragDrop)
        self.setDefaultDropAction(QtCore.Qt.MoveAction)

    def startDrag(self, _actions):
        if (gesture := getattr(self, 'body_ownership_drag', None)) is not None:
            gesture.start()

    def dragEnterEvent(self, event):
        if (gesture := getattr(self, 'body_ownership_drag', None)) is not None:
            gesture.enter(event)
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if (gesture := getattr(self, 'body_ownership_drag', None)) is not None:
            gesture.move(event)
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        if (gesture := getattr(self, 'body_ownership_drag', None)) is not None:
            gesture.leave()
        event.accept()

    def dropEvent(self, event):
        if (gesture := getattr(self, 'body_ownership_drag', None)) is not None:
            gesture.drop(event)
        else:
            event.ignore()

    def _set_object_checked(self, key, visible):
        item = self.object_rows.get(key)
        if item is not None:
            item.setCheckState(0, QtCore.Qt.Checked if visible else QtCore.Qt.Unchecked)

    def set_object_visibility(self, values):
        groups = {}
        bodies_changed = False
        with QtCore.QSignalBlocker(self):
            for key, visible in values.items():
                item = self.object_rows.get(key)
                state = QtCore.Qt.Checked if visible else QtCore.Qt.Unchecked
                if item is None or item.data(0, QtCore.Qt.CheckStateRole) is None or item.checkState(0) == state:
                    continue
                item.setCheckState(0, state)
                if key[0] == 'component':
                    self._set_component_visibility(item, visible)
                    bodies_changed = True
                elif self._set_geometry_visibility(item, visible, apply_body=False):
                    bodies_changed = True
                parent = item.parent()
                groups[id(parent)] = parent
            if bodies_changed:
                self._apply_body_visibility()
            for group in groups.values():
                if group is not None:
                    self._sync_group_visibility(group)
        if bodies_changed:
            self.body_visibility_changed.emit()
        self.manager.sync_timeline_geometry_visibility()
        self.manager.plotter.render()
        self.sync_scene_selection(preserve=[key for key in self.selected_object_keys()
                                            if key[0] in ('joint', 'surface_body')])

    def rename_display_object(self, key, name):
        kind, identity = key
        item = self.object_rows.get(key)
        if item is None:
            raise ValueError('The project object is no longer available.')
        name = validate_display_name(name)
        if kind == 'body':
            bodies = list(self.manager.current_part.solids())
            ids = self._current_body_ids()
            body_id = ids[identity]
            if body_id is not None and ids.count(body_id) == 1:
                entry = {'id': body_id, 'name': name}
            else:
                reference = describe_body(bodies[identity])
                resolve_body_reference(reference, bodies)
                entry = {'reference': reference, 'name': name}
            previous = self._resolved_body_labels(bodies, ids).get(identity)
            self.body_labels = [label for label in self.body_labels if label is not previous]
            self.body_labels.append(entry)
        elif kind == 'origin':
            self.origin_labels[identity] = name
        elif kind == 'construction':
            next(plane for plane in self.manager.construction_planes if plane['name'] == identity)['label'] = name
        elif kind == 'legacy_sketch':
            self.manager.sketchs_data[identity]['label'] = name
        with QtCore.QSignalBlocker(self):
            item.setData(0, self.GENERATED_LABEL_ROLE, None)
            item.setText(0, name)
            item.setToolTip(0, f'{name} ({identity})' if kind == 'origin' else name)
            if kind == 'body':
                self._sync_body_gate_hint(item, identity)
        if self.query:
            self.filter_objects(self.query)

    def _set_generated_label(self, item, template, index):
        item.setData(0, self.GENERATED_LABEL_ROLE, (template, index))
        title = self._translate(template).format(index=index)
        item.setText(0, title)
        item.setToolTip(0, title)

    def _resolved_body_labels(self, bodies, ids):
        resolved = {}
        descriptions = None
        for entry in self.body_labels:
            if 'id' in entry:
                if ids.count(entry['id']) == 1:
                    resolved[ids.index(entry['id'])] = entry
            else:
                if descriptions is None:
                    descriptions = self._body_descriptions(bodies)
                try:
                    index = resolve_body_reference(entry['reference'], bodies, descriptions=descriptions)
                    resolved[index] = entry
                except ValueError:
                    continue
        return resolved

    def set_document_name(self, name, tooltip, *, unnamed=False):
        self._document_display = name, tooltip, unnamed
        self._sync_document_name()

    def _sync_document_name(self):
        name, tooltip, unnamed = self._document_display
        self.document.setText(0, self._translate(name) if unnamed else name)
        self.document.setToolTip(0, self._translate(tooltip) if unnamed else tooltip)

    @staticmethod
    def _add_item(parent, name, icon):
        item = QtWidgets.QTreeWidgetItem(parent, [name])
        item.setIcon(0, tool_icon(icon))
        item.setToolTip(0, name)
        return item

    def _add_command(self, group, name, command, icon):
        item = self._add_item(self.groups[group], name, icon)
        item.setData(0, QtCore.Qt.UserRole + 1, command)
        return item

    def set_named_views(self, names):
        group = self.groups['Named Views']
        for index in reversed(range(group.childCount())):
            child = group.child(index)
            command = child.data(0, QtCore.Qt.UserRole + 1)
            if isinstance(command, str) and command.startswith('view:'):
                group.takeChild(index)
        for name in names:
            self._add_command('Named Views', name, f'view:{name}', 'view_menu')
        self.filter_objects(self.query)

    def _selection_set_menu(self, item):
        if item is None or item.parent() is not self.groups['Selection Sets']:
            return None
        command = item.data(0, QtCore.Qt.UserRole + 1)
        if not command or not command.startswith('selection_set:'):
            return None
        menu = QtWidgets.QMenu(self)
        select = menu.addAction(self._translate('Select Set'))
        update = menu.addAction(self._translate('Update with Current Selection'))
        manager = self.manager
        idle = manager is not None and not (
            manager.interaction_locked or manager.sketch_editing or manager.selecting_sketch_plane)
        select.setEnabled(idle)
        update.setEnabled(bool(idle and manager.project_selection.keys()))
        select.triggered.connect(lambda: self.command_requested.emit(command))
        update.triggered.connect(lambda: self.command_requested.emit('update_' + command))
        return menu

    def set_selection_sets(self, sets):
        group = self.groups['Selection Sets']
        commands = [group.child(index).data(0, QtCore.Qt.UserRole + 1)
                    for index in range(group.childCount())]
        if commands == [f'selection_set:{name}' for name in sets]:
            return
        group.takeChildren()
        for name in sets:
            self._add_command('Selection Sets', name, f'selection_set:{name}', 'folder')
        group.setHidden(not sets)
        if sets:
            group.setExpanded(True)
        self.filter_objects(self.query)

    def expanded_groups(self):
        if self.unfiltered_expansion is not None:
            return self.unfiltered_expansion[1].copy()
        return [name for name, item in self.groups.items() if item.isExpanded()]

    def restore_expansion(self, groups):
        if self.unfiltered_expansion is not None:
            root, _, branch_states = self.unfiltered_expansion
            self.unfiltered_expansion = root, list(groups), branch_states
            return
        for name, item in self.groups.items():
            item.setExpanded(name in groups)
        self.tree_changed.emit()

    def _run_command(self, item, _column):
        command = item.data(0, QtCore.Qt.UserRole + 1)
        if command:
            self.command_requested.emit(command)

    def event(self, event):
        kind = event.type()
        if kind in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress) and event.key() in (
                QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
            item = self.currentItem()
            command = item.data(0, QtCore.Qt.UserRole + 1) if item is not None else None
            if command:
                if kind == QtCore.QEvent.KeyPress:
                    self.command_requested.emit(command)
                event.accept()
                return True
        return super().event(event)

    def visible_rows_height(self, *, limit=None):
        height = 8
        item = self.document
        while item is not None and (limit is None or height < limit):
            height += self.visualItemRect(item).height()
            item = self.itemBelow(item)
        return height

    def refresh(self, manager):
        if manager is not self.manager:
            manager.project_selection.changed = self.sync_scene_selection
        self.manager = manager
        old_mask = self._component_hidden_bodies
        joint_rows = tuple(key for key in self.selected_object_keys() if key[0] in ('joint', 'motion_link', 'tangent_relationship'))
        with QtCore.QSignalBlocker(self):
            self._mesh_groups.before_component_refresh()
            try:
                self._refresh_geometry(manager)
            finally:
                self._mesh_groups.after_component_refresh()
        self._sync_component_origin_scene(render=True)
        if old_mask != self._component_hidden_bodies:
            self.body_visibility_changed.emit()
        self.filter_objects(self.query)
        self.sync_scene_selection(preserve=joint_rows, preserve_mesh=True)
        self.tree_changed.emit()

    def _mesh_row(self, mesh):
        row = QtWidgets.QTreeWidgetItem([mesh.name])
        row.setIcon(0, tool_icon('tessellate_body'))
        # A mesh key never becomes a native solid/face selection.
        row.setData(0, QtCore.Qt.UserRole, ('mesh', mesh.identity))
        row.setData(0, self.OBJECT_ROLE, ('mesh', mesh.identity))
        row.setData(0, QtCore.Qt.UserRole + 1, f'mesh_properties:{mesh.identity}')
        self._update_mesh_row_hint(mesh, row)
        row.setCheckState(0, QtCore.Qt.Checked if mesh.visible else QtCore.Qt.Unchecked)
        return row

    def _update_mesh_row_hint(self, mesh, row):
        tip = self._translate('{count} triangles').format(count=f'{mesh.geometry.triangle_count:,}')
        if mesh.face_groups:
            tip += ' · ' + self._translate('{count} face groups').format(count=f'{mesh.group_count:,}')
        if mesh.attachment is not None:
            owner = self.object_rows.get(('component', mesh.attachment.occurrence))
            if owner is not None:
                label = owner.data(0, self.COMPONENT_NAME_ROLE) or owner.text(0)
                tip += ' · ' + self._translate('Owner component: {name}').format(name=label)
            else:
                tip += ' · ' + self._translate('Owner component unavailable')
        row.setToolTip(0, '<qt>' + escape(row.text(0)) + '<br>' + escape(tip) + '</qt>')

    def mesh_item(self, identity):
        return self._mesh_groups.mesh_row(identity)

    def mesh_visibility_rows_transaction(self, before, after):
        return self._mesh_groups.visibility_transaction(before, after)

    def append_mesh_rows_transaction(self, before, added):
        return self.replace_mesh_rows_transaction(before, (*before, *added), append_only=True)

    def replace_mesh_rows_transaction(self, before, after, *, append_only=False):
        return self._mesh_groups.replace_transaction(before, after, append_only=append_only)

    def set_mesh_rows(self, meshes):
        self._mesh_groups.reset(meshes)

    def surface_operation(self, identity):
        graph = self.manager.parametric_graph if self.manager is not None else None
        return getattr(graph.results.get(identity), 'operation', None) if graph is not None else None

    def set_surface_body_rows(self, rows):
        if rows == self._surface_body_rows:
            return
        self._surface_body_rows = rows
        group = self.groups['Surface Bodies']
        with QtCore.QSignalBlocker(self):
            empty = not group.childCount()
            selected = {item.data(0, self.OBJECT_ROLE)[1] for item in self.selectedItems()
                        if item in self._surface_body_items.values()}
            self._surface_body_items.clear()
            group.takeChildren()
            for identity, name, visible in rows:
                row = self._add_item(group, name, 'plane')
                # Surface modelers can use this Browser selection even though
                # saved surface actors are not globally pickable on the canvas.
                key = 'surface_body', identity
                row.setData(0, QtCore.Qt.UserRole, key)
                row.setData(0, self.OBJECT_ROLE, key)
                self._surface_body_items[key] = row
                row.setSelected(identity in selected)
                if edit := _SURFACE_EDIT_COMMANDS.get(self.surface_operation(identity)):
                    row.setData(0, QtCore.Qt.UserRole + 1, f'surface_body_{edit[1]}:{identity}')
                row.setCheckState(0, QtCore.Qt.Checked if visible else QtCore.Qt.Unchecked)
            self._sync_group_visibility(group)
            group.setHidden(not rows)
            if empty and rows:
                group.setExpanded(True)
        self.filter_objects(self.query)

    def item_for_object_key(self, key):
        if key[0] == 'mesh':
            return self.mesh_item(key[1])
        return self._surface_body_items.get(key) if key[0] == 'surface_body' else self.object_rows.get(key)

    @staticmethod
    def _sketch_annotation_row(kind):
        from UI.model.sketch_dimensions import DIMENSION_NAMES
        if kind in DIMENSION_NAMES:
            icon = {
                'angle': 'dimension_angle', 'line_angle': 'dimension_line_angle', 'arc_sweep': 'dimension_arc_sweep',
                'horizontal_distance': 'dimension_horizontal', 'vertical_distance': 'dimension_vertical',
                'radius': 'dimension_radius', 'arc_radius': 'dimension_radius',
                'diameter': 'dimension_diameter', 'arc_diameter': 'dimension_diameter',
            }.get(kind, 'dimension_distance')
            return 'Dimensions', DIMENSION_NAMES[kind].title(), icon
        family = next((name for name in ('fixed', 'parallel', 'perpendicular', 'tangent', 'curvature',
                                         'equal', 'concentric', 'symmetric', 'point_on')
                       if kind == name or kind.startswith(name + '_')), kind)
        family = 'coincident' if family == 'point_on' else family
        title = {'fixed': 'Fix', 'symmetric': 'Symmetry'}.get(family, family.replace('_', ' ').title())
        return 'Constraints', title, 'constraint_' + family

    def _remember_annotation_expansion(self):
        for name, group in self._annotation_groups.items():
            self._annotation_expanded[name] = group.isExpanded()

    def _forget_annotation_tree(self):
        self._remember_annotation_expansion()
        self.sketch_annotation_rows.clear()
        self._hovered_annotation = None
        for group in self._annotation_groups.values():
            group.parent().removeChild(group)
        self._annotation_groups.clear()
        if self._draft_sketch is not None:
            self.groups['Sketches'].removeChild(self._draft_sketch)
            self._draft_sketch = None

    @staticmethod
    def _sketch_is_fully_constrained(graph, identity):
        sketch = graph.results.get(identity) if graph is not None else None
        state = getattr(sketch, 'constraint_status', None)
        return bool(getattr(state, 'points', None)) and getattr(state, 'status', None) == 'fully_constrained'

    def _set_sketch_definition_icon(self, item, graph, identity):
        complete = self._sketch_is_fully_constrained(graph, identity)
        status = self._translate('Fully constrained') if complete else ''
        if item.data(0, QtCore.Qt.AccessibleDescriptionRole) == status:
            return
        if complete and self._fully_constrained_icon is None:
            icon = QtGui.QIcon()
            for size in (32, 64):
                pixmap = tool_icon('sketch').pixmap(size, size)
                painter = QtGui.QPainter(pixmap)
                painter.setRenderHint(QtGui.QPainter.Antialiasing)
                painter.scale(size / 32., size / 32.)
                painter.setPen(QtCore.Qt.NoPen)
                painter.setBrush(QtGui.QColor('#26895b'))
                painter.drawEllipse(QtCore.QRectF(16., 16., 15., 15.))
                pen = QtGui.QPen(QtGui.QColor('white'), 2.)
                pen.setCapStyle(QtCore.Qt.RoundCap)
                pen.setJoinStyle(QtCore.Qt.RoundJoin)
                painter.setPen(pen)
                painter.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(19.5, 23.7), QtCore.QPointF(22.5, 26.4),
                                                     QtCore.QPointF(27.5, 20.7)]))
                painter.end()
                icon.addPixmap(pixmap)
            self._fully_constrained_icon = icon
        item.setIcon(0, self._fully_constrained_icon if complete else tool_icon('sketch'))
        self._set_constraint_status(item, complete)

    def _set_constraint_status(self, item, complete):
        status = self._translate('Fully constrained') if complete else ''
        item.setData(0, QtCore.Qt.AccessibleDescriptionRole, status)
        item.setToolTip(0, f'{item.text(0)} · {status}' if status else item.text(0))

    def set_sketch_annotations(self, feature):
        # Only the entries that affect Browser rows are in the signature.
        # Pointer movement and a solver rebuild with identical rows do not
        # churn the tree, reset scroll position, or drop keyboard focus.
        signature = None if feature is None else (
            feature.id, feature.name,
            tuple((entry.get('kind', 'constraint'), entry.get('driven', False), entry.get('parameter_name'))
                  for entry in feature.parameters.get('constraints', ())),
        )
        self._annotation_feature = feature
        if signature == self._annotation_signature:
            if feature is not None:
                row = self.object_rows.get(('sketch', feature.id), self._draft_sketch)
                if row is not None:
                    with QtCore.QSignalBlocker(self):
                        self._set_sketch_definition_icon(row, getattr(self.manager, 'history_edit_graph', None), feature.id)
            return
        old_id = self._annotation_signature[0] if self._annotation_signature is not None else None
        self._annotation_signature = signature
        with QtCore.QSignalBlocker(self):
            self._forget_annotation_tree()
            if old_id is not None and (feature is None or old_id != feature.id):
                if (row := self.object_rows.get(('sketch', old_id))) is not None:
                    self._set_sketch_definition_icon(row, getattr(self.manager, 'parametric_graph', None), old_id)
            if feature is None or old_id != feature.id:
                self._annotation_expanded.clear()
            self._populate_sketch_annotations()
        self.filter_objects(self.query)
        self.sync_scene_selection()
        self.tree_changed.emit()

    def _populate_sketch_annotations(self):
        feature = self._annotation_feature
        if feature is None:
            return
        parent = self.object_rows.get(('sketch', feature.id))
        sketches = self.groups['Sketches']
        if parent is None:
            parent = self._draft_sketch = self._add_item(sketches, feature.name, 'sketch')
        self._set_sketch_definition_icon(parent, getattr(self.manager, 'history_edit_graph', None), feature.id)
        sketches.setHidden(False)
        sketches.setExpanded(True)
        parent.setExpanded(True)
        for group_name in ('Constraints', 'Dimensions'):
            group = self._add_item(parent, self._translate(group_name), 'folder')
            group.setFlags(group.flags() & ~QtCore.Qt.ItemIsSelectable)
            group.setExpanded(self._annotation_expanded.get(group_name, True))
            self._annotation_groups[group_name] = group
        for index, entry in enumerate(feature.parameters.get('constraints', ())):
            group_name, title, icon = self._sketch_annotation_row(entry.get('kind', 'constraint'))
            row = self._add_item(self._annotation_groups[group_name], title, icon)
            row.setIcon(0, chrome_icon(icon, self.palette()))
            row.setData(0, self.SKETCH_ANNOTATION_ROLE, index)
            self._label_sketch_annotation(row, entry, title)
            self.sketch_annotation_rows[index] = row

    def _label_sketch_annotation(self, row, entry, title):
        from UI.model.sketch_dimensions import DIMENSION_NAMES

        translated = self._translate(title)
        if (canonical := DIMENSION_NAMES.get(entry.get('kind'))) is not None:
            candidate = self._translate(canonical)
            if candidate != canonical:
                translated = candidate
        row.setText(0, translated)
        details = [translated]
        if entry.get('parameter_name'):
            details.append(str(entry['parameter_name']))
        if entry.get('driven'):
            details.append(self._translate('Reference dimension'))
        row.setToolTip(0, ' · '.join(details))

    def _sync_annotation_labels(self):
        for name, group in self._annotation_groups.items():
            label = self._translate(name)
            group.setText(0, label)
            group.setToolTip(0, label)
        if self._annotation_feature is None:
            return
        constraints = self._annotation_feature.parameters.get('constraints', ())
        for index, row in self.sketch_annotation_rows.items():
            if index < len(constraints):
                entry = constraints[index]
                _, title, _ = self._sketch_annotation_row(entry.get('kind', 'constraint'))
                self._label_sketch_annotation(row, entry, title)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.PaletteChange and (feature := getattr(self, '_annotation_feature', None)):
            constraints = feature.parameters.get('constraints', ())
            for index, row in self.sketch_annotation_rows.items():
                if index < len(constraints):
                    _, _, icon = self._sketch_annotation_row(constraints[index].get('kind', 'constraint'))
                    row.setIcon(0, chrome_icon(icon, self.palette()))

    def _hover_sketch_annotation(self, index):
        if index == self._hovered_annotation:
            return
        self._hovered_annotation = index
        if self.manager is not None:
            self.manager.preview_browser_sketch_annotation(index)

    def _selected_sketch_annotations(self):
        return [index for row in self.selectedItems()
                if (index := row.data(0, self.SKETCH_ANNOTATION_ROLE)) is not None]

    def _delete_sketch_annotations(self):
        if self.manager is None or not self._selected_sketch_annotations():
            return False
        return self.manager.delete_history_constraints(self._selected_sketch_annotations())

    def _register_object(self, item, key):
        item.setData(0, self.OBJECT_ROLE, key)
        self.object_rows[key] = item

    def _branch_key(self, row):
        # A geometry refresh can replace the QTreeWidgetItems while a search is open.
        if key := row.data(0, self.OBJECT_ROLE):
            return tuple(key)
        for role in (self.BODY_DROP_ROLE, self.COMPONENT_SKETCH_FOLDER, self.COMPONENT_DATUM_FOLDER,
                     QtCore.Qt.UserRole + 12):
            if (identity := row.data(0, role)) is not None:
                return role, identity
        if key := row.data(0, QtCore.Qt.UserRole):
            return tuple(key)
        for name, folder in self._annotation_groups.items():
            if row is folder:
                return 'annotation', name
        return row

    def filter_objects(self, text):
        if text != self.query:
            self.mark_revealed(None)
            self._hover_eye(None)
            self._highlight_joint(None)
        self.query = text
        words = text.casefold().split()
        if words and self.unfiltered_expansion is None:
            self.unfiltered_expansion = self.document.isExpanded(), self.expanded_groups(), {}
        branch_states = self.unfiltered_expansion[2] if self.unfiltered_expansion else {}
        relationships = (self.joint_group, self.motion_link_group, self.tangent_group)
        if not words and self.unfiltered_expansion is None:
            # The common geometry refresh doesn't need to walk every leaf again.
            for name, group in self.groups.items():
                if name == 'Relationships':
                    group.setHidden(not any(branch.childCount() for branch in relationships))
                else:
                    group.setHidden(name != 'Origin' and not group.childCount())
            self.tree_changed.emit()
            return

        def visit(row, prefix):
            path = prefix
            if words:
                path += ' ' + row.text(0).casefold()
                if generated := row.data(0, self.GENERATED_LABEL_ROLE):
                    path += ' ' + generated[0].format(index=generated[1]).casefold()
            children = row.childCount()
            any_visible = False
            for i in range(children):
                if visit(row.child(i), path):
                    any_visible = True
            if row is self.groups['Relationships']:
                show = any_visible
            elif not children and (row in relationships or (
                    row.parent() is self.document and row is not self.groups['Origin'])):
                show = False
            else:
                show = any_visible or all(word in path for word in words)
            row.setHidden(not show)
            if children:
                if row.parent() is not self.document:
                    key = self._branch_key(row)
                    if words:
                        branch_states.setdefault(key, row.isExpanded())
                    elif key in branch_states:
                        row.setExpanded(branch_states[key])
                if words and any_visible:
                    row.setExpanded(True)
            return show

        with QtCore.QSignalBlocker(self):
            if words:
                self.document.setExpanded(True)
            for label, group in self.groups.items():
                visit(group, label.casefold())
            if not words and self.unfiltered_expansion is not None:
                root, expansion, _ = self.unfiltered_expansion
                self.unfiltered_expansion = None
                self.document.setExpanded(root)
                self.restore_expansion(expansion)
        self.tree_changed.emit()

    def _add_reviewed_selection_action(self,menu,label,keys):
        manager=self.manager
        graph,part=manager.parametric_graph,manager.current_part
        keys=tuple(keys)
        action=menu.addAction(self._translate(label))
        section(action, 'Component ownership' if label == 'Select Owning Component' else 'Component selection')
        action.setEnabled(bool(keys) and self.visibility_editable()
                          and all(key in self.object_rows for key in keys))
        action.triggered.connect(lambda:self._select_reviewed_objects(manager,graph,part,keys))
        return action

    def _select_reviewed_objects(self,manager,graph,part,keys):
        # A context menu can remain open during a document or Timeline change.
        # Neither an occurrence ID nor a body ordinal is reassigned implicitly.
        if (manager is not self.manager or manager.parametric_graph is not graph
                or manager.current_part is not part or not self.visibility_editable()
                or not manager.scene_selection_enabled()
                or any(key not in self.object_rows for key in keys)):
            return False
        with QtCore.QSignalBlocker(self):
            self.clearSelection()
            for key in keys:
                row=self.object_rows[key]
                parent=row.parent()
                while parent is not None:
                    parent.setExpanded(True)
                    parent=parent.parent()
                row.setSelected(True)
            self.setCurrentItem(self.object_rows[keys[0]],0,QtCore.QItemSelectionModel.NoUpdate)
        self._select_in_scene()
        self.scrollToItem(self.object_rows[keys[0]])
        self.tree_changed.emit()
        return True

    def selected_move_occurrences(self):
        """None means body mode; an empty tuple signals a mixed selection."""
        roles = [item.data(0, self.COMPONENT_ROLE) for item in self.selectedItems()]
        if not any(roles):
            return None
        return tuple(role[0] for role in roles) if all(roles) else ()

    def selected_object_keys(self):
        return [tuple(key) for item in self.selectedItems()
                if (key := item.data(0, self.OBJECT_ROLE)) is not None]

    def _select_in_scene(self):
        keys = self.selected_object_keys()
        if self.body_target_picker is not None:
            self.body_target_picker(keys)
            return
        if self.manager is not None and getattr(self.manager, 'history_edit_id', None) is not None:
            indices = self._selected_sketch_annotations()
            if indices:
                self.manager.set_history_selection([('constraint', index) for index in indices])
                return
            if any(kind == 'constraint' for kind, _ in self.manager.history_selection_items):
                self.manager.set_history_selection([])
        if (keys or not self.selectedItems()) and self.manager is not None:
            self.manager.project_selection.select([key for key in keys if key[0] not in ('joint', 'motion_link', 'tangent_relationship')])
            visibility = self.manager.object_visibility
            gated = [key for key in keys
                     if key[0] in ('joint', 'motion_link', 'tangent_relationship')
                     or (key[0] == 'surface_body' and not self.manager.project_selection.surface_available(key[1]))
                     or (key[0] == 'mesh' and not self.manager.project_selection.mesh_available(key[1]))
                     or not visibility.visible(project_object_category(self.manager, key))]
            self.sync_scene_selection(preserve=gated)
            self._highlight_joint(next((key[1] for key in keys if key[0] == 'joint'), None))

    def show_body_targets(self, targets):
        self.show_inspection_targets('body', targets)

    def show_inspection_targets(self, kind, targets):
        with QtCore.QSignalBlocker(self):
            self.clearSelection()
            for index in sorted(targets):
                if (item := self.object_rows.get((kind, index))) is not None:
                    item.setSelected(True)

    @staticmethod
    def _ancestors_expanded(item):
        while (item := item.parent()) is not None:
            if not item.isExpanded():
                return False
        return True

    def sync_scene_selection(self, *, preserve=(), preserve_mesh=False):
        if self.body_target_picker is not None:
            return
        if self.manager is None:
            return
        keys = self.manager.project_selection.keys() | set(preserve)
        self._highlight_joint(next((key[1] for key in keys if key[0] == 'joint'), None))
        self.scene_selection_changed.emit()
        mesh_items = ((('mesh', identity), item) for identity, item in self._mesh_groups.items.items())
        items = (*self.object_rows.items(), *self._surface_body_items.items(), *mesh_items)
        rows = [item for key, item in items if key in keys]
        if preserve_mesh:
            rows.extend(item for item in self.selectedItems() if item not in rows
                        and (mesh := item.data(0, QtCore.Qt.UserRole)) and mesh[0] == 'mesh')
        rows.extend(self.sketch_annotation_rows[index] for kind, index in getattr(self.manager, 'history_selection_items', ())
                    if kind == 'constraint' and index in self.sketch_annotation_rows)
        if set(rows) == set(self.selectedItems()) and all(self._ancestors_expanded(row) for row in rows):
            return
        expanded = False
        with QtCore.QSignalBlocker(self):
            self.clearSelection()
            for item in rows:
                parent = item.parent()
                while parent is not None:
                    if not parent.isExpanded():
                        parent.setExpanded(True)
                        expanded = True
                    parent = parent.parent()
                item.setSelected(True)
            current = self.currentItem()
            first = current if current in rows else next(iter(rows), None)
            self.setCurrentItem(first, 0, QtCore.QItemSelectionModel.NoUpdate)
        if expanded:
            self.tree_changed.emit()
        if first is not None:
            self.scrollToItem(first)

    def selectionCommand(self, index, event=None):
        if (isinstance(event, QtGui.QMouseEvent) and event.button() == QtCore.Qt.RightButton
                and self.selectionModel() is not None and self.selectionModel().isSelected(index)):
            return QtCore.QItemSelectionModel.NoUpdate
        return super().selectionCommand(index, event)

    def eye_rect(self, index):
        if index.data(QtCore.Qt.CheckStateRole) is None:
            return QtCore.QRect()
        option = QtWidgets.QStyleOptionViewItem()
        option.rect = self.visualRect(index)
        return VisibilityDelegate.eye_rect(option)

    def drawBranches(self, painter, rect, index):
        draw_branches(self, painter, rect, index)

    def _update_marker(self, attribute, index):
        previous = getattr(self, attribute)
        current = QtCore.QPersistentModelIndex(index) if index is not None else QtCore.QPersistentModelIndex()
        if previous != current:
            setattr(self, attribute, current)
            for changed in (previous, current):
                if changed.isValid():
                    self.viewport().update(self.visualRect(QtCore.QModelIndex(changed)))

    def mark_revealed(self, item):
        self._update_marker('revealed_index', self.indexFromItem(item) if item is not None else None)

    def _hover_eye(self, index):
        self._update_marker('hover_eye_index', index)
        self.viewport().setCursor(QtCore.Qt.PointingHandCursor if index is not None and self.visibility_editable()
                                  else QtCore.Qt.ArrowCursor)

    def _highlight_joint(self, identity):
        if self.joint_symbols.highlight(identity) and self.manager is not None:
            self.manager.plotter.render()

    def viewportEvent(self, event):
        if event.type() == QtCore.QEvent.Leave:
            self._hover_eye(None)
            self._hover_sketch_annotation(None)
            self._highlight_joint(next((key[1] for key in self.selected_object_keys() if key[0] == 'joint'), None))
        elif event.type() == QtCore.QEvent.ToolTip:
            index = self.indexAt(event.pos())
            if self.eye_rect(index).contains(event.pos()):
                state = index.data(QtCore.Qt.CheckStateRole)
                action = self._translate('Hide' if state == QtCore.Qt.Checked.value else 'Show')
                text = (f'{action} {index.data()}' if self.visibility_editable()
                        else self._translate('Visibility is unavailable during this operation.'))
                QtWidgets.QToolTip.showText(event.globalPos(), text, self.viewport(), self.eye_rect(index))
                return True
        return super().viewportEvent(event)

    def mouseMoveEvent(self, event):
        pos = event.position().toPoint()
        index = self.indexAt(pos)
        self._hover_eye(index if self.eye_rect(index).contains(pos) else None)
        self._hover_sketch_annotation(index.data(self.SKETCH_ANNOTATION_ROLE))
        row = index.data(self.OBJECT_ROLE)
        selected = next((key[1] for key in self.selected_object_keys() if key[0] == 'joint'), None)
        self._highlight_joint(row[1] if row and row[0] == 'joint' else selected)
        if not self.eating_eye_release:
            super().mouseMoveEvent(event)

    def mousePressEvent(self, event):
        pos = event.position().toPoint()
        index = self.indexAt(pos)
        if event.button() == QtCore.Qt.LeftButton and self.eye_rect(index).contains(pos):
            self.eating_eye_release = True
            self.pressed_eye_index = QtCore.QPersistentModelIndex(index)
            event.accept()
            return
        self.mark_revealed(None)
        select_object = (event.button() == QtCore.Qt.LeftButton and event.modifiers() == QtCore.Qt.NoModifier
                         and index.data(self.OBJECT_ROLE) is not None and len(self.selectedItems()) == 1
                         and self.selectionModel().isSelected(index))
        super().mousePressEvent(event)
        if select_object:
            self._select_in_scene()

    def mouseReleaseEvent(self, event):
        if self.eating_eye_release and event.button() == QtCore.Qt.LeftButton:
            pos = event.position().toPoint()
            index = self.indexAt(pos)
            if (self.visibility_editable() and index == self.pressed_eye_index
                    and self.eye_rect(index).contains(pos)):
                item = self.itemFromIndex(index)
                state = item.checkState(0)
                item.setCheckState(0, QtCore.Qt.Unchecked if state == QtCore.Qt.Checked else QtCore.Qt.Checked)
            self.eating_eye_release = False
            self.pressed_eye_index = QtCore.QPersistentModelIndex()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        pos = event.position().toPoint()
        if event.button() == QtCore.Qt.LeftButton and self.eye_rect(self.indexAt(pos)).contains(pos):
            self.eating_eye_release = True
            self.pressed_eye_index = QtCore.QPersistentModelIndex()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        if event.key() == QtCore.Qt.Key_Delete and self._delete_sketch_annotations():
            event.accept()
            return
        if event.key() == QtCore.Qt.Key_Space and (item := self.currentItem()) is not None:
            if item.data(0, QtCore.Qt.CheckStateRole) is not None:
                if self.visibility_editable():
                    state = item.checkState(0)
                    item.setCheckState(0, QtCore.Qt.Unchecked if state == QtCore.Qt.Checked else QtCore.Qt.Checked)
                event.accept()
                return
        super().keyPressEvent(event)

    def component_rows(self):
        def descendants(parent):
            for index in range(parent.childCount()):
                row = parent.child(index)
                if row.data(0, self.COMPONENT_ROLE) is not None:
                    yield row
                    yield from descendants(row)

        return descendants(self.groups['Components'])

    def _component_body_folder(self, row):
        return next((child for i in range(row.childCount()) if
                     (child := row.child(i)).data(0, self.BODY_DROP_ROLE) is not None), None)

    def _component_sketch_folder(self, row):
        return next((child for index in range(row.childCount())
                     if (child := row.child(index)).data(0, self.COMPONENT_SKETCH_FOLDER) is not None), None)

    def _component_datum_folder(self,row):
        return next((child for i in range(row.childCount())
                     if (child:=row.child(i)).data(0,self.COMPONENT_DATUM_FOLDER) is not None),None)

    @staticmethod
    def _component_origin_folder(row):
        return next((child for index in range(row.childCount()) if
                     (role := (child := row.child(index)).data(0, QtCore.Qt.UserRole))
                     and role[0] == 'component_origin_group'), None)

    def _translate_origin_folder(self, folder):
        folder.setText(0, self._translate('Origin'))
        folder.setToolTip(0, folder.text(0))
        for index in range(folder.childCount()):
            item = folder.child(index)
            _, (_, part) = item.data(0, QtCore.Qt.UserRole)
            name = ('Origin Point' if part == 'point' else '{axis} Axis' if len(part) == 1 else '{axis} Plane')
            item.setText(0, self._translate(name).format(axis=part))
            item.setToolTip(0, item.text(0))

    def _add_component_origin_folder(self, row, identity, expanded):
        from UI.model.component_origin_frame import ORIGIN_PARTS

        folder = self._add_item(row, 'Origin', 'user_coordinate_system')
        folder.setData(0, QtCore.Qt.UserRole, ('component_origin_group', identity))
        folder.setFlags(folder.flags() & ~QtCore.Qt.ItemIsSelectable)
        for part in ORIGIN_PARTS:
            item = self._add_item(folder, part, 'plane' if len(part) == 2 else 'user_coordinate_system')
            item.setFlags(item.flags() & ~QtCore.Qt.ItemIsSelectable)
            item.setData(0, QtCore.Qt.UserRole, ('component_origin_part', (identity, part)))
        self._translate_origin_folder(folder)
        self._sync_origin_checks(folder, identity)
        folder.setExpanded(expanded)

    def _sync_origin_checks(self, folder, identity):
        saved = self._component_origin_visibility.get(identity, [])
        with QtCore.QSignalBlocker(self):
            for index in range(folder.childCount()):
                item = folder.child(index)
                _, (_, part) = item.data(0, QtCore.Qt.UserRole)
                item.setCheckState(0, QtCore.Qt.Checked if part in saved else QtCore.Qt.Unchecked)
            self._sync_group_visibility(folder)

    def component_origin_snapshot(self):
        return deepcopy(self._component_origin_visibility)

    def set_component_origin_visibility(self, values):
        from UI.model.component_origin_frame import validate_component_origins

        self._component_origin_visibility = validate_component_origins(values)
        for row in self.component_rows():
            origin = self._component_origin_folder(row)
            if origin is not None:
                self._sync_origin_checks(origin, origin.data(0, QtCore.Qt.UserRole)[1])
        self._sync_component_origin_scene(render=True)

    def set_component_origins_suspended(self, suspended):
        self._component_origins_suspended = bool(suspended)
        self._sync_component_origin_scene()

    def _sync_component_origin_scene(self, *, render=False):
        if self.manager is None:
            return False
        flags = {} if self._component_origins_suspended else self._component_origin_visibility
        changed = self.component_origin_scene.sync(self.manager, flags, self.hidden_components)
        if changed and render:
            self.manager.plotter.render()
        return changed

    def _change_component_origin_visibility(self, element, role, visible):
        from UI.model.component_origin_frame import ORIGIN_PARTS, change_origin_visibility

        if role[0] == 'component_origin_group':
            identity, parts, folder = role[1], ORIGIN_PARTS, element
        else:
            (identity, part), folder = role[1], element.parent()
            parts = (part,)
        if not self.visibility_editable():
            self._sync_origin_checks(folder, identity)
            return
        self.set_component_origin_visibility(change_origin_visibility(
            self._component_origin_visibility, identity, parts, visible))


    def set_component_swatches(self, enabled):
        self.component_swatches_enabled = bool(enabled)
        with QtCore.QSignalBlocker(self):
            for row in self.component_rows():
                self._apply_component_swatch(row)
        self.viewport().update()

    def set_component_color_cycling(self, enabled):
        enabled = bool(enabled)
        if self.component_color_cycling == enabled:
            return False
        self.component_color_cycling = enabled
        self.set_component_swatches(self.component_swatches_enabled)
        self._update_body_coloring()
        return True

    def prefer_appearance_preview(self, enabled):
        if self.suspend_component_colors != enabled:
            self.suspend_component_colors = enabled
            if self.component_color_cycling:
                self._update_body_coloring()

    def _apply_component_swatch(self, item):
        from UI.model.timeline_component_scope import component_color

        occurrence, _definition = item.data(0, self.COMPONENT_ROLE)
        item.setData(0, self.COMPONENT_SWATCH_ROLE, component_color(occurrence)
                     if self.component_swatches_enabled or self.component_color_cycling else None)

    def _component_expansion(self):
        return {row.data(0, self.COMPONENT_ROLE)[0]:
                (row.isExpanded(), folder.isExpanded() if (folder := self._component_body_folder(row)) is not None else None)
                for row in self.component_rows()}

    def _sync_design_type_row(self):
        from UI.model.design_intent import DESIGN_LABELS, HYBRID_DESIGN

        graph = getattr(self.manager, 'parametric_graph', None)
        value = getattr(graph, 'design_intent', HYBRID_DESIGN)
        label = self._translate(DESIGN_LABELS.get(value, DESIGN_LABELS[HYBRID_DESIGN]))
        self.design_type_row.setText(0, self._translate('Design type: {type}').format(type=label))
        self.design_type_row.setToolTip(0, self.design_type_row.text(0))

    def _refresh_geometry(self, manager):
        self._sync_design_type_row()
        groups = self.groups
        self.object_rows.clear()
        self._forget_annotation_tree()
        components_group = groups['Components']
        expansion = self._component_expansion()
        origin_expansion = {folder.data(0, QtCore.Qt.UserRole)[1]: folder.isExpanded()
                            for row in self.component_rows()
                            if (folder := self._component_origin_folder(row)) is not None}
        sketch_expansion = {folder.data(0, self.COMPONENT_SKETCH_FOLDER): folder.isExpanded()
                            for row in self.component_rows()
                            if (folder := self._component_sketch_folder(row)) is not None}
        datum_expansion={folder.data(0,self.COMPONENT_DATUM_FOLDER):folder.isExpanded()
                         for row in self.component_rows()
                         if (folder:=self._component_datum_folder(row)) is not None}
        from UI.model.component_datum_scope import datum_occurrence_index
        datum_owners=datum_occurrence_index(manager.parametric_graph)
        datum_folders={}
        origin_frames = self.component_origin_scene.sync_index(manager)
        graph = manager.parametric_graph
        creations, _ = component_projection(graph)
        by_body, members, _ = manager.project_selection.component_index() if creations else ({}, {}, {})
        components_group.takeChildren()
        if not expansion and creations:
            components_group.setExpanded(True)
        body_folders = {}
        sketch_folders = {}
        definition_counts = Counter(creation.definition.identity for creation in creations.values())
        occurrence_serial = Counter()
        definition_rows = {}
        pose_status = self._component_pose_status()
        for step_id, creation in creations.items():
            definition, occurrence = creation.definition, creation.occurrence
            identity = occurrence.identity
            feature = graph.feature_step(step_id)
            external = feature is not None and feature.kind == EXTERNAL_KIND
            parent = definition_rows.get(occurrence.owner_definition_id, components_group)
            row = self._add_item(parent, definition.name, 'external_component' if external else 'combine')
            definition_rows.setdefault(definition.identity, row)
            row.setData(0, self.COMPONENT_ROLE, (identity, definition.identity))
            occurrence_serial[definition.identity] += 1
            label = (f'{definition.name}:{occurrence_serial[definition.identity]}'
                     if definition_counts[definition.identity] > 1 else definition.name)
            row.setData(0, self.COMPONENT_NAME_ROLE, label)
            self._apply_component_swatch(row)
            self._register_object(row, ('component', identity))
            source = (feature.parameters['basename'], feature.parameters['revision'][:12]) if external else None
            row.setData(0, self.COMPONENT_DETAILS_ROLE, (definition.part_number, definition.description, source))
            self._translate_component_row(row, pose_status)
            expanded, bodies_expanded = expansion.get(identity, (True, True))
            if members.get(identity):
                folder = self._add_item(row, self._translate('Bodies'), 'folder')
                folder.setFlags(folder.flags() & ~QtCore.Qt.ItemIsSelectable)
                folder.setData(0, self.BODY_DROP_ROLE, identity)
                folder.setExpanded(bodies_expanded is not False)
                body_folders[identity] = folder
            if identity in origin_frames.roots or origin_frames.display_frame(identity) is not None:
                self._add_component_origin_folder(row, identity, origin_expansion.get(identity, False))
            row.setExpanded(expanded)
        construction = groups['Construction planes']
        pattern_open = {key: child.isExpanded() for i in range(construction.childCount())
                        if (child := construction.child(i)) is not None
                        and isinstance(key := child.data(0, QtCore.Qt.UserRole + 12), str)}
        pattern_rows = {}
        for name in ('Origin', 'Bodies', 'Sketches', 'Construction planes', 'Joint Origins'):
            item = groups[name]
            previously_empty = not item.childCount()
            item.takeChildren()
            if previously_empty and name in ('Bodies', 'Sketches'):
                item.setExpanded(True)
        for name in ('XY', 'XZ', 'YZ'):
            label = self.origin_labels.get(name, name)
            item = self._add_item(groups['Origin'], label, 'plane')
            if label != name:
                item.setToolTip(0, f'{label} ({name})')
            self._register_object(item, ('origin', name))
            actor = manager.plotter.actors.get(f'helper_{name}')
            item.setData(0, QtCore.Qt.UserRole, ('origin', name))
            item.setCheckState(0, QtCore.Qt.Checked if manager.object_visibility.intent(actor) else QtCore.Qt.Unchecked)
        if manager.current_part is not None:
            actor = manager.plotter.actors.get('main_part')
            old_mask = self._component_hidden_bodies
            self._resolve_component_mask()
            if actor is not self._body_actor:
                self._last_visibility_mesh = None
                self._visibility_mappers = None
                self._body_description_cache = None
                self._body_actor = actor
                self._body_mesh = self._body_display_mesh = actor.mapper.dataset if actor is not None else None
                self.appearance_finish_texture = None
                self.appearance_albedo_texture = None
                self.appearance_pattern_warning = None
                self._resolve_hidden_bodies()
                if self.hidden_bodies:
                    self._apply_body_visibility()
                else:
                    self._update_body_coloring()
            elif old_mask != self._component_hidden_bodies:
                self._apply_body_visibility()
            elif graph is not self._appearance_graph and (
                    self.component_color_cycling or self._presented_material_colors or self._component_opacities
                    or (graph is not None and graph.body_material_base_colors())):
                self._update_body_coloring()
            self._appearance_graph = graph
            bodies = list(manager.current_part.solids())
            ids = self._current_body_ids() if self.body_labels or graph is not None else ()
            labels = self._resolved_body_labels(bodies, ids) if self.body_labels else {}
            for index, _ in enumerate(bodies):
                parent = body_folders.get(by_body.get(index), groups['Bodies'])
                derived = derived_label(graph, ids[index]) if graph is not None and index < len(ids) else None
                title = labels.get(index, {}).get('name', derived[0] if derived else '')
                item = self._add_item(parent, title, 'derive_solid' if derived and derived[2] else 'box')
                if not title:
                    self._set_generated_label(item, 'Body {index}', index + 1)
                if derived and derived[2]:
                    args = graph.feature_step(derived[1]).parameters
                    item.setData(0, self.DERIVE_SOURCE_ROLE, (args['basename'], args['revision'][:12]))
                self._register_object(item, ('body', index))
                self._set_appearance_row(item, self._rendered_body_colors.get(index), self._rendered_body_opacities.get(index))
                item.setData(0, QtCore.Qt.UserRole, ('body', index))
                item.setCheckState(0, QtCore.Qt.Unchecked if index in self._manually_hidden_bodies else QtCore.Qt.Checked)
        else:
            self._body_actor = self._body_mesh = self._body_display_mesh = None
            self._last_visibility_mesh = None
            self._visibility_mappers = None
            self.appearance_finish_texture = None
            self.appearance_albedo_texture = None
            self.appearance_pattern_warning = None
            self._colored_actor = self._body_topology = self._body_id_cache = self._body_description_cache = None
            self._rendered_body_colors = {}
            self._rendered_body_opacities = {}
            self._presented_material_colors = {}
            self._presented_component_colors = {}
            self._appearance_graph = None
            self._manually_hidden_bodies.clear()
            self._component_hidden_bodies = set()
        graph = manager.parametric_graph
        if graph is not None:
            from UI.model.component_sketch_scope import read_sketch_scope

            steps = graph.features
            for feature in steps:
                if 'sketch' in feature.kind:
                    linked_sketch = feature.kind == DERIVE_SKETCH_KIND
                    scope = read_sketch_scope(feature.parameters) if feature.kind == 'planar_sketch' else None
                    parent = groups['Sketches']
                    if scope is not None:
                        component = self.object_rows.get(('component', scope[1]))
                        if component is None:
                            continue
                        if scope[1] not in sketch_folders:
                            folder = self._add_item(component, self._translate('Sketches'), 'folder')
                            folder.setFlags(folder.flags() & ~QtCore.Qt.ItemIsSelectable)
                            folder.setData(0, self.COMPONENT_SKETCH_FOLDER, scope[1])
                            folder.setExpanded(sketch_expansion.get(scope[1], True))
                            sketch_folders[scope[1]] = folder
                        parent = sketch_folders[scope[1]]
                    item = self._add_item(parent, feature.name, 'derive_sketch' if linked_sketch else 'sketch')
                    if linked_sketch:
                        args = feature.parameters
                        item.setData(0, self.DERIVE_SOURCE_ROLE, (args['basename'], args['revision'][:12]))
                        item.setToolTip(0, '<qt>' + escape(self._derive_hint(item)) + '</qt>')
                    else:
                        self._set_sketch_definition_icon(item, graph, feature.id)
                    self._register_object(item, ('sketch', feature.id))
                    if feature.kind in ('planar_sketch', 'rectangle_sketch', 'spatial_sketch', DERIVE_SKETCH_KIND) and feature.id in graph.results:
                        actors = self._sketch_actors(manager, feature.id)
                        item.setData(0, QtCore.Qt.UserRole, ('sketch', feature.id))
                        item.setCheckState(0, QtCore.Qt.Checked if any(manager.object_visibility.intent(actor) for actor in actors) else QtCore.Qt.Unchecked)
                elif feature.kind in JOINT_ORIGIN_KINDS:
                    item = self._add_item(groups['Joint Origins'], feature.name, 'user_coordinate_system')
                    self._register_object(item, ('datum', feature.id))
                    live = live_joint_frame(graph, feature.id, features=steps)
                    if live is not None:
                        item.setData(0, QtCore.Qt.UserRole, ('datum', feature.id))
                        item.setCheckState(0, QtCore.Qt.Checked if feature.id in manager.visible_datum_planes else QtCore.Qt.Unchecked)
                        data = graph.results[feature.id]
                        mode = {'joint_origin_between_faces': 'Between two opposing planar faces',
                                'joint_origin_edge_intersection': 'Intersection of two straight edges',
                                'joint_origin_circle_center': 'Circular edge center',
                                'joint_origin_face_center': 'Planar face centroid'}.get(feature.kind, 'Root XYZ orientation')
                        parts = [mode]
                        if data.direction is not None:
                            parts.append('X is based on a projected straight edge')
                        elif data.body_x is not None:
                            parts.append('X follows the owning body')
                    else:
                        parts = ['Joint origin is suppressed or no longer attached to its original body and occurrence.']
                    item.setData(0, self.JOINT_HINT_ROLE, parts)
                    item.setToolTip(0, ' · '.join(map(self._translate, parts)))
                elif feature.kind in ('construction_pattern', 'construction_mirror'):
                    row = self._add_item(groups['Construction planes'], feature.name, 'folder')
                    row.setFlags(row.flags() & ~QtCore.Qt.ItemIsSelectable)
                    row.setExpanded(pattern_open.get(feature.id, True))
                    row.setData(0, QtCore.Qt.UserRole + 12, feature.id)
                    pattern_rows[feature.id] = row
                elif feature.kind in ('datum_plane', 'datum_axis', 'datum_point'):
                    icon = {'datum_plane': 'plane', 'datum_axis': 'line', 'datum_point': 'point'}[feature.kind]
                    group = groups['Construction planes']
                    if occurrence:=datum_owners.get(feature.id):
                        component=self.object_rows.get(('component',occurrence))
                        if component is None:
                            continue
                        if occurrence not in datum_folders:
                            folder=self._add_item(component,self._translate('Construction planes'),'folder')
                            folder.setFlags(folder.flags() & ~QtCore.Qt.ItemIsSelectable)
                            folder.setData(0,self.COMPONENT_DATUM_FOLDER,occurrence)
                            folder.setExpanded(datum_expansion.get(occurrence,True))
                            datum_folders[occurrence]=folder
                        group=datum_folders[occurrence]
                    is_pattern_child = feature.parameters.get('method') in (
                        'construction_pattern_instance', 'construction_mirror_instance')
                    if is_pattern_child:
                        group = pattern_rows.get(feature.input_id, group)
                    item = self._add_item(group, feature.name, icon)
                    self._register_object(item, ('datum', feature.id))
                    if feature.parameters.get('method') == 'assembly_context_point':
                        item.setToolTip(0, self._translate(
                            'Cached assembly reference point. Refresh it from the original assembly occurrence.'))
                    if feature.id in graph.results:
                        item.setData(0, QtCore.Qt.UserRole, ('datum', feature.id))
                        item.setCheckState(0, QtCore.Qt.Checked if feature.id in manager.visible_datum_planes else QtCore.Qt.Unchecked)
                    elif is_pattern_child:
                        item.setForeground(0, self.palette().color(QtGui.QPalette.PlaceholderText))
                        item.setToolTip(0, self._translate(graph.blocked.get(feature.id, 'Unavailable')))
        else:
            for index, (identity, sketch) in enumerate(manager.sketchs_data.items(), 1):
                if ('legacy_sketch', identity) in manager.removed_project_objects:
                    continue
                item = self._add_item(groups['Sketches'], sketch.get('label', ''), 'sketch')
                if 'label' not in sketch:
                    self._set_generated_label(item, 'Sketch {index}', index)
                self._register_object(item, ('legacy_sketch', identity))
                item.setData(0, QtCore.Qt.UserRole, ('legacy_sketch', identity))
                item.setCheckState(0, QtCore.Qt.Checked if any(manager.object_visibility.intent(actor) for actor in self._sketch_actors(manager, identity, legacy=True)) else QtCore.Qt.Unchecked)
        for index, plane in enumerate(manager.construction_planes, 1):
            if ('construction', plane['name']) in manager.removed_project_objects:
                continue
            item = self._add_item(groups['Construction planes'], plane.get('label', ''), 'plane')
            if 'label' not in plane:
                self._set_generated_label(item, 'Offset plane {index}', index)
            self._register_object(item, ('construction', plane['name']))
            self._actor_checkbox(item, plane.get('name'))
        for name in ('Bodies', 'Components', 'Sketches', 'Construction planes', 'Joint Origins'):
            groups[name].setHidden(not groups[name].childCount())
        self._refresh_joints(manager)
        self._populate_sketch_annotations()
        for group in (*groups.values(), *body_folders.values(), *datum_folders.values(),
                      *sketch_folders.values(), *pattern_rows.values()):
            self._sync_group_visibility(group)

    def _refresh_joints(self, manager):
        repaint = self.joint_symbols.sync(manager.parametric_graph, manager.plotter)
        was_empty = not self.joint_group.childCount()
        self.joint_group.takeChildren()
        for entry in self.joint_symbols.rows.values():
            item = self._add_item(self.joint_group, self._translate(entry.name), entry.kind)
            self._register_object(item, ('joint', entry.identity))
            if entry.endpoints:
                item.setData(0, QtCore.Qt.UserRole, ('joint', entry.identity))
                item.setCheckState(0, QtCore.Qt.Checked if entry.identity in self.joint_symbols.intent else QtCore.Qt.Unchecked)
                participants = [endpoint.label for endpoint in entry.endpoints]
                text = self._translate('Participants: {names}').format(names=' · '.join(participants))
            else:
                item.setForeground(0, self.palette().color(QtGui.QPalette.PlaceholderText))
                text = self._translate('Suppressed joint') if entry.state == 'suppressed' else (
                    self._translate(entry.error) if entry.error else self._translate('Joint is unavailable'))
            item.setToolTip(0, '<qt>' + escape(text) + '</qt>')
        self.motion_link_group.takeChildren()
        graph = manager.parametric_graph
        for step in (graph.steps_of_kind(MOTION_LINK_KIND) if graph is not None else ()):
            row = self._add_item(self.motion_link_group, self._translate(step.name), 'motion_link_scalar_pair')
            self._register_object(row, ('motion_link', step.id))
            if step.suppressed or step.id not in graph.results:
                row.setForeground(0, self.palette().color(QtGui.QPalette.PlaceholderText))
                hint = self._translate('Suppressed Motion Link' if step.suppressed else graph.blocked.get(step.id, ''))
            else:
                link = graph.results[step.id]
                from UI.model.document_units import LENGTH_UNITS
                from UI.model.rigid_joint import SLIDER_JOINT_KIND
                units = getattr(manager, 'document_units', 'mm')
                first, second = (graph.feature_name(key) for key in link.endpoints)
                shifts = []
                for i, (kind, value) in enumerate(zip(link.kinds, link.ratio_units, strict=True)):
                    if i == 1 and link.reverse:
                        value = -value
                    if kind == SLIDER_JOINT_KIND:
                        shifts.append(f'{value / LENGTH_UNITS[units]:+.8g} {units}')
                    else:
                        shifts.append(f'{value:+.8g}°')
                hint = self._translate('{first} ↔ {second}: {delta1} → {delta2}').format(
                    first=first, second=second, delta1=shifts[0], delta2=shifts[1])
            row.setToolTip(0, '<qt>' + escape(hint) + '</qt>')
        self.tangent_group.takeChildren()
        if graph is not None:
            for step in graph.steps_of_kind('tangent_slider_relationship'):
                row = self._add_item(self.tangent_group, self._translate(step.name), 'tangent_slider_relationship')
                self._register_object(row, ('tangent_relationship', step.id))
                if step.suppressed or step.id not in graph.results:
                    row.setForeground(0, self.palette().color(QtGui.QPalette.PlaceholderText))
                    hint = self._translate('Suppressed Tangency') if step.suppressed else self._translate(
                        graph.blocked.get(step.id, 'Tangent relationship is unavailable.'))
                else:
                    driver = step.parameters.get('driver')
                    support = graph.feature_name(driver) if driver else self._translate('Fixed support')
                    hint = self._translate('{support} → {follower}').format(
                        support=support, follower=graph.feature_name(step.parameters['follower']))
                row.setToolTip(0, '<qt>' + escape(hint) + '</qt>')
        has_rows = bool(self.joint_symbols.rows)
        has_links = bool(self.motion_link_group.childCount())
        has_tangent = bool(self.tangent_group.childCount())
        self.groups['Relationships'].setHidden(not (has_rows or has_links or has_tangent))
        self.tangent_group.setHidden(not has_tangent)
        self.joint_group.setHidden(not has_rows)
        self.motion_link_group.setHidden(not has_links)
        if was_empty and has_rows and not self.query:
            self.groups['Relationships'].setExpanded(True)
            self.joint_group.setExpanded(True)
        self._sync_group_visibility(self.joint_group)
        if repaint:
            manager.plotter.render()

    def _actor_checkbox(self, item, name):
        self._actors_checkbox(item, [name] if name else [])

    @staticmethod
    def _sketch_actors(manager, feature_id, *, legacy=False):
        profile_key = 'legacy_sketch_id' if legacy else 'sketch_id'
        actors = [manager.plotter.actors.get(profile['name'])
                  for profile in manager.profiles if profile.get(profile_key) == feature_id]
        actors.extend(getattr(manager, 'sketch_spatial_by_feature', {}).get(feature_id, ()))
        return [actor for actor in actors if actor is not None]

    def export_visibility(self):
        manager = self.manager
        planes = [i for i, plane in enumerate(manager.construction_planes)
                  if (actor := manager.plotter.actors.get(plane['name'])) is not None and manager.object_visibility.intent(actor)]
        sketch_ids = dict.fromkeys([*(p['sketch_id'] for p in manager.profiles if p.get('sketch_id')),
                                    *getattr(manager, 'sketch_spatial_by_feature', {})])
        visible = [feature_id for feature_id in sketch_ids
                   if isinstance(feature_id, str) and any(manager.object_visibility.intent(actor) for actor in self._sketch_actors(manager, feature_id))]
        settings = {'hidden_bodies': [], 'hidden_body_refs': list(self.hidden_body_refs), 'hidden_body_ids': list(self.hidden_body_ids),
                    'visible_planes': planes, 'visible_sketch': visible[0] if visible else None}
        if self.hidden_components:
            settings['hidden_components'] = sorted(self.hidden_components)
        if len(visible) > 1:
            settings['visible_sketches'] = visible
        if self.body_labels:
            settings['body_labels'] = list(self.body_labels)
        if self.origin_labels:
            settings['origin_labels'] = dict(self.origin_labels)
        if manager.visible_datum_planes:
            settings['visible_datum_planes'] = sorted(manager.visible_datum_planes)
        joint_ids = self.joint_symbols.intent.intersection(self.joint_symbols.rows)
        if joint_ids:
            settings['visible_joint_symbols'] = sorted(joint_ids)
        axes = [axis for axis in ('XY', 'XZ', 'YZ')
                if (actor := manager.plotter.actors.get(f'helper_{axis}')) is not None and manager.object_visibility.intent(actor)]
        if axes:
            settings['visible_origin_planes'] = axes
        return settings

    def reset_visibility(self):
        self.joint_symbols.reset()
        self._component_origin_visibility = {}
        self._component_origins_suspended = False
        self.component_origin_scene.clear()
        self._manually_hidden_bodies.clear()
        self.hidden_components.clear()
        self._component_hidden_bodies = set()
        self.hidden_body_refs.clear()
        self.hidden_body_ids.clear()
        self.body_labels.clear()
        self.origin_labels.clear()

    def _current_body_ids(self):
        graph = self.manager.parametric_graph
        part = self.manager.current_part
        cached = self._body_id_cache
        if cached is not None and cached[0] is part and cached[1] is graph:
            return cached[2].copy()
        bodies = list(part.solids())
        feature = next((item for item in reversed(graph.features) if item.id in graph.results
                        and hasattr(graph.results[item.id], 'solids') and graph.results[item.id].solids()), None) if graph else None
        output = [None] * len(bodies)
        if feature is not None:
            source = list(graph.results[feature.id].solids())
            names = graph.body_names.get(feature.id, ())
            lookup = {}
            for index, body in enumerate(source):
                lookup[body] = names[index] if body not in lookup and index < len(names) else None
            output = [lookup.get(body) for body in bodies]
        self._body_id_cache = part, graph, output
        return output.copy()

    def body_topology(self, bodies=None):
        part = self.manager.current_part
        if self._body_topology is None or self._body_topology[0] is not part:
            known = getattr(self.manager, '_selection_body_groups', None)
            if known is not None and known[0] is part and (known[1] >= 0).all():
                self._body_topology = part, BodyTopology(known[1], {})
            else:
                self._body_topology = part, BodyTopology.from_part(part, list(part.solids()) if bodies is None else bodies)
        return self._body_topology[1]

    def _body_descriptions(self, bodies=None):
        # Labels, visibility and colors describe the same CAD bodies, not
        # the currently visible subset of the display mesh. A new part or
        # actor (including remeshing the same part) invalidates the batch.
        part = self.manager.current_part
        cached = self._body_description_cache
        if cached is None or cached[0] is not part or cached[1] is not self._body_actor:
            prepared = getattr(self.manager, '_prepared_body_descriptions', None)
            if prepared is not None and prepared[0] is part and prepared[1] is self._body_actor:
                cached = self._body_description_cache = prepared
            else:
                descriptions = BodyDescriptions(part.solids() if bodies is None else bodies, describe_body)
                cached = self._body_description_cache = part, self._body_actor, descriptions
        return cached[2]

    def _resolve_hidden_bodies(self):
        self._manually_hidden_bodies = set()
        if self.manager.current_part is None:
            return
        bodies = list(self.manager.current_part.solids())
        unresolved = 0
        names = self._current_body_ids()
        for name in self.hidden_body_ids:
            matches = [i for i, candidate in enumerate(names) if candidate == name]
            if len(matches) == 1: self._manually_hidden_bodies.add(matches[0])
            else: unresolved += 1
        remaining = []
        descriptions = self._body_descriptions(bodies) if self.hidden_body_refs else None
        for reference in self.hidden_body_refs:
            try:
                index = resolve_body_reference(reference, bodies, descriptions=descriptions)
            except ValueError:
                unresolved += 1
            else:
                self._manually_hidden_bodies.add(index)
                name = names[index]
                if name is not None and names.count(name) == 1:
                    if name not in self.hidden_body_ids:
                        self.hidden_body_ids.append(name)
                    continue
            remaining.append(reference)
        self.hidden_body_refs = remaining
        if unresolved:
            self.manager.status_callback(f'{unresolved} hidden body reference(s) could not be resolved; visibility was not guessed.')

    def restore_visibility(self, manager, settings):
        self.refresh(manager)
        bodies = list(manager.current_part.solids()) if manager.current_part is not None else []
        self.hidden_body_refs = list(settings.get('hidden_body_refs', []))
        self.hidden_body_ids = list(settings.get('hidden_body_ids', []))
        self.hidden_components = set(settings.get('hidden_components', ()))
        self.body_labels = list(settings.get('body_labels', []))
        self.origin_labels = dict(settings.get('origin_labels', {}))
        if not self.hidden_body_refs and not self.hidden_body_ids:
            self.hidden_body_refs = [deepcopy(self._body_descriptions(bodies)[i])
                                     for i in settings['hidden_bodies'] if i < len(bodies)]
        self._resolve_hidden_bodies()
        self._apply_body_visibility()
        self.body_visibility_changed.emit()
        for i, plane in enumerate(manager.construction_planes):
            actor = manager.plotter.actors.get(plane['name'])
            if actor is not None:
                shown = i in settings['visible_planes'] and ('construction', plane['name']) not in manager.removed_project_objects
                manager.set_construction_actor_visible(actor, shown)
        ids = settings.get('visible_sketches', [settings['visible_sketch']])
        for key in self.object_rows:
            if key[0] == 'sketch' and key[1] not in ids:
                for actor in self._sketch_actors(manager, key[1]):
                    manager.object_visibility.set(actor, 'sketch', False)
        for feature_id in ids:
            if not feature_id or manager.parametric_graph is None or feature_id not in manager.parametric_graph.results:
                continue
            try:
                manager.show_browser_sketch(feature_id)
            except ValueError as exc:
                manager.status_callback(str(exc))
        axes = settings.get('visible_origin_planes', ())
        if axes and not manager.start_helper_planes:
            manager.show_origin_planes(visible=False, render=False)
        for axis in ('XY', 'XZ', 'YZ'):
            actor = manager.plotter.actors.get(f'helper_{axis}')
            if actor is not None:
                manager.object_visibility.set(actor, 'origin', axis in axes)
        self.joint_symbols.intent = set(settings.get('visible_joint_symbols', ()))
        self.joint_symbols.sync(manager.parametric_graph, manager.plotter, force=True)
        datum_ids = set(settings.get('visible_datum_planes', ()))
        for feature_id in manager.visible_datum_planes - datum_ids:
            manager.set_datum_plane_visible(feature_id, False)
        for feature_id in datum_ids:
            manager.set_datum_plane_visible(feature_id, True)
        if axes or datum_ids:
            manager.refresh_camera_clipping()
        self.refresh(manager)
        manager.plotter.render()

    def _actors_checkbox(self, item, names):
        actors = [self.manager.plotter.actors.get(name) for name in names]
        actors = [actor for actor in actors if actor is not None]
        if actors:
            item.setData(0, QtCore.Qt.UserRole, ('actors', names))
            item.setCheckState(0, QtCore.Qt.Checked if any(self.manager.object_visibility.intent(actor) for actor in actors) else QtCore.Qt.Unchecked)

    def _visibility_changed(self, item, column):
        if (surface := item.data(0, self.SURFACE_ROLE)) is not None:
            verb = 'show' if item.checkState(0) == QtCore.Qt.Checked else 'hide'
            self.command_requested.emit(f'surface_{verb}:{surface}')
            return
        if (mass := item.data(0, self.MASS_ROLE)) is not None:
            verb = 'show' if item.checkState(0) == QtCore.Qt.Checked else 'hide'
            self.command_requested.emit(f'mass_{verb}:{mass}')
            return
        if (section := item.data(0, self.SECTION_ROLE)) is not None:
            verb = 'show' if item.checkState(0) == QtCore.Qt.Checked else 'hide'
            self.command_requested.emit(f'section_{verb}:{section}')
            return
        if self.manager is None or item.data(0, QtCore.Qt.CheckStateRole) is None:
            return
        visible = item.checkState(0) == QtCore.Qt.Checked
        if self._mesh_groups.is_mesh_group(item):
            identities = tuple(child.data(0, QtCore.Qt.UserRole)[1] for child in self._visibility_children(item))
            if identities:
                self.mesh_group_visibility_requested.emit(identities, visible)
            return
        role = item.data(0, QtCore.Qt.UserRole)
        if role and role[0] == 'mesh':
            self.mesh_visibility_requested.emit(role[1], visible)
            return
        if role and role[0] in ('component_origin_group', 'component_origin_part'):
            self._change_component_origin_visibility(item, role, visible)
            return
        target_state = QtCore.Qt.Checked if visible else QtCore.Qt.Unchecked
        bodies_changed = False
        separate_changes = []

        def apply(row):
            role = row.data(0, QtCore.Qt.UserRole)
            if role and role[0] == 'surface_body':
                separate_changes.append(tuple(role))
                return False
            return self._set_geometry_visibility(row, visible, apply_body=False)

        with QtCore.QSignalBlocker(self):
            if item.data(0, self.COMPONENT_ROLE) is not None:
                self._set_component_visibility(item, visible)
                bodies_changed = True
            elif role is None and item.childCount():
                for child in self._visibility_children(item):
                    if child.checkState(0) != target_state:
                        child.setCheckState(0, target_state)
                        if apply(child):
                            bodies_changed = True
                self._sync_group_visibility(item)
            else:
                bodies_changed = apply(item)
                self._sync_group_visibility(item.parent())
            if bodies_changed:
                self._apply_body_visibility()
        if bodies_changed:
            self.body_visibility_changed.emit()
        for kind, identity in separate_changes:
            self.surface_body_visibility_requested.emit(identity, visible)
        if any(kind == 'surface_body' for kind, _ in separate_changes):
            self._surface_body_rows = tuple(
                (key, name, visible if ('surface_body', key) in separate_changes else shown)
                for key, name, shown in self._surface_body_rows)
        self.manager.sync_timeline_geometry_visibility()
        self.manager.plotter.render()
        self.sync_scene_selection(preserve=[key for key in self.selected_object_keys() if key[0] == 'joint'])

    @staticmethod
    def _visibility_children(group):
        return [group.child(i) for i in range(group.childCount()) if group.child(i).data(0, QtCore.Qt.UserRole)]

    def _sync_group_visibility(self, group):
        if group.data(0, self.COMPONENT_ROLE) is not None:
            self._sync_component_eye(group)
            return
        states = {item.checkState(0) for item in self._visibility_children(group)}
        if len(states) > 1:
            group.setCheckState(0, QtCore.Qt.PartiallyChecked)
        elif states:
            group.setCheckState(0, states.pop())
        else:
            group.setData(0, QtCore.Qt.CheckStateRole, None)

    def _set_geometry_visibility(self, item, visible, *, apply_body=True):
        data = item.data(0, QtCore.Qt.UserRole)
        if not visible and data[0] in ('actors', 'origin', 'datum', 'sketch', 'legacy_sketch'):
            self.manager.clear_scene_hover(render=False)
        if data[0] == 'origin':
            name = f'helper_{data[1]}'
            actor = self.manager.plotter.actors.get(name)
            if actor is None and visible:
                self.manager.show_origin_planes(visible=False, render=False)
                actor = self.manager.plotter.actors.get(name)
            if actor is not None:
                self.manager.object_visibility.set(actor, 'origin', visible)
                self.manager.refresh_camera_clipping()
        elif data[0] == 'joint':
            self.joint_symbols.set_visible(data[1], visible)
        elif data[0] == 'datum':
            self.manager.set_datum_plane_visible(data[1], visible)
            self.manager.refresh_camera_clipping()
        elif data[0] == 'actors':
            for name in data[1]:
                actor = self.manager.plotter.actors.get(name)
                if actor is not None:
                    self.manager.set_construction_actor_visible(actor, visible)
        elif data[0] in ('sketch', 'legacy_sketch'):
            legacy = data[0] == 'legacy_sketch'
            if not self.manager.sketch_editing:
                if visible:
                    try:
                        self.manager.show_browser_sketch(data[1], legacy=legacy)
                    except ValueError as exc:
                        self.manager.status_callback(str(exc))
                else:
                    for actor in self._sketch_actors(self.manager, data[1], legacy=legacy):
                        self.manager.object_visibility.set(actor, 'sketch', False)
            shown = any(self.manager.object_visibility.intent(actor) for actor in self._sketch_actors(self.manager, data[1], legacy=legacy))
            item.setCheckState(0, QtCore.Qt.Checked if shown else QtCore.Qt.Unchecked)
        elif data[0] == 'body':
            names = self._current_body_ids()
            name = names[data[1]]
            if visible:
                self._manually_hidden_bodies.discard(data[1])
                if name is not None:
                    self.hidden_body_ids = [candidate for candidate in self.hidden_body_ids if candidate != name]
                self.hidden_body_refs = [ref for ref in self.hidden_body_refs
                                         if not self._reference_matches_index(ref, data[1])]
            else:
                if name is not None and names.count(name) == 1:
                    self.hidden_body_ids.append(name)
                else:
                    descriptions = self._body_descriptions()
                    reference = descriptions[data[1]]
                    try:
                        resolve_body_reference(reference, descriptions.bodies, descriptions=descriptions)
                    except ValueError as exc:
                        self.manager.status_callback(str(exc))
                        item.setCheckState(0, QtCore.Qt.Checked)
                        return
                    self.hidden_body_refs.append(deepcopy(reference))
                self._manually_hidden_bodies.add(data[1])
            if apply_body:
                self._apply_body_visibility()
            return True
        return False

    def _reference_matches_index(self, reference, index):
        descriptions = self._body_descriptions()
        try:
            return resolve_body_reference(reference, descriptions.bodies, descriptions=descriptions) == index
        except ValueError:
            return False

    def _set_appearance_row(self, item, color, opacity):
        item.setData(0, self.APPEARANCE_ROLE, color)
        item.setData(0, self.OPACITY_ROLE, opacity)
        self._sync_body_gate_hint(item, item.data(0, self.OBJECT_ROLE)[1])

    def body_opacity(self, index):
        return self._rendered_body_opacities.get(index, DEFAULT_BODY_OPACITY)

    def apply_body_opacity(self, targets, opacity):
        bodies = list(self.manager.current_part.solids())
        draft = edit_body_appearances(self._body_appearances, bodies, self._current_body_ids(),
                                      targets, opacity=opacity)
        if draft == self._body_appearances:
            return False
        self.set_body_appearances(draft)
        return True

    def component_opacity(self, occurrence):
        return self._component_opacities.get(occurrence, DEFAULT_BODY_OPACITY)

    def component_opacity_snapshot(self):
        return self._component_opacities.copy()

    def set_component_opacities(self, values):
        from UI.model.component_opacity import validate_component_opacities

        checked = validate_component_opacities(values)
        if checked == self._component_opacities:
            return False
        self._component_opacities = checked
        self._update_body_coloring()
        if self.manager is not None:
            self.manager.plotter.render()
        return True

    def apply_component_opacity(self, targets, opacity):
        from UI.model.component_opacity import edit_component_opacities

        draft = edit_component_opacities(self.manager.parametric_graph, self._component_opacities, targets, opacity)
        return self.set_component_opacities(draft)

    def body_appearance_snapshot(self):
        return deepcopy(self._body_appearances)

    def face_appearance_snapshot(self):
        return deepcopy(self._face_appearances)

    def face_appearance_index(self, bodies=None):
        part, graph = self.manager.current_part, self.manager.parametric_graph
        cached = self._face_appearance_index
        if cached is None or cached[0] is not part or cached[1] is not graph:
            bodies = list(part.solids()) if bodies is None else bodies
            index = FaceAppearanceIndex(part, bodies, self._current_body_ids(), self.body_topology(bodies).owners)
            self._face_appearance_index = cached = part, graph, index
        return cached[2]

    def set_face_appearances(self, entries):
        self._face_appearances = validate_face_appearances(entries)
        self.preview_face_appearances(None)

    def preview_face_appearances(self, entries):
        self.preview_appearance(faces=entries)

    def appearance_palette_snapshot(self):
        return deepcopy(self._appearance_palette)

    def set_appearance_palette(self, entries):
        self._appearance_palette = validate_appearance_palette(entries)

    def set_body_appearances(self, entries, *, bind_legacy=False):
        entries = validate_body_appearances(entries)
        manager = self.manager
        if (bind_legacy and manager is not None and manager.parametric_graph is not None
                and manager.current_part is not None and any(isinstance(entry['body'], dict) for entry in entries)):
            bodies = tuple(manager.current_part.solids())
            names = self._current_body_ids()
            if any(names):
                entries = bind_legacy_body_appearances(entries, bodies, names,
                                                       descriptions=self._body_descriptions(bodies))
        self._body_appearances = entries
        self.preview_body_appearances(None)

    def preview_body_appearances(self, entries):
        self.preview_appearance(bodies=entries)

    def preview_appearance(self, *, bodies=_KEEP_APPEARANCE, faces=_KEEP_APPEARANCE):
        draft_bodies = (self._appearance_preview if bodies is _KEEP_APPEARANCE else
                        None if bodies is None else validate_body_appearances(bodies))
        draft_faces = (self._face_appearance_preview if faces is _KEEP_APPEARANCE else
                       None if faces is None else validate_face_appearances(faces))
        self._appearance_preview, self._face_appearance_preview = draft_bodies, draft_faces
        self._update_body_coloring()
        if self.manager is not None and self.manager.plotter is not None:
            self.manager.plotter.render()

    def finish_appearance_preview(self, *, bodies=None, faces=None, palette=None):
        # Commit both layers together: don't show a frame of new body color
        # with old face overrides during Done/Cancel or an explicit recolor.
        new_bodies = self._body_appearances if bodies is None else validate_body_appearances(bodies)
        new_faces = self._face_appearances if faces is None else validate_face_appearances(faces)
        new_palette = self._appearance_palette if palette is None else validate_appearance_palette(palette)
        validate_appearance_links(new_palette, new_bodies, new_faces)
        self._body_appearances, self._face_appearances, self._appearance_palette = new_bodies, new_faces, new_palette
        self.preview_appearance(bodies=None, faces=None)

    def set_appearance_display(self, enabled):
        self._appearance_display_enabled = enabled
        if self._colored_actor is not None:
            set_body_coloring_enabled(self._colored_actor, enabled)
        self.set_actor_surface_textures(self._body_actor, enabled=enabled)

    def set_actor_surface_textures(self, actor, *, enabled):
        if actor is not None:
            set_finish_texture(actor, self.appearance_finish_texture, enabled=enabled,
                               albedo=self.appearance_albedo_texture)

    @staticmethod
    def _resolved_patterns(index, styles):
        return {face: (index.pattern_frame(face, style['pattern']), style['pattern'])
                for face, style in styles.items() if 'pattern' in style}

    def preflight_face_patterns(self, faces):
        # Use full topology even when the current viewport hides some bodies.
        if self._body_mesh is None:
            raise ValueError('A planar pattern requires a triangulated solid.')
        index = self.face_appearance_index()
        patterns = self._resolved_patterns(index, index.resolve_styles(faces))
        build_planar_pattern_layer(self._body_mesh, {}, patterns)

    def _update_body_coloring(self):
        entries = self._body_appearances if self._appearance_preview is None else self._appearance_preview
        actor = self._body_actor
        faces = (self._face_appearances if self._face_appearance_preview is None
                 else self._face_appearance_preview)
        colors, opacities, face_styles, finish_keys = {}, {}, {}, {}
        component_opacities = {}
        part = self.manager.current_part if self.manager is not None else None
        owners = None
        face_index = None
        component_colors = {}
        base_colors = {}
        cycle = self.component_color_cycling and not self.suspend_component_colors
        graph = getattr(self.manager, 'parametric_graph', None)
        if (entries or faces or cycle or graph is not None) and actor is not None and part is not None:
            bodies = list(part.solids())
            descriptions = self._body_descriptions(bodies) if any(isinstance(entry['body'], dict) for entry in entries) else None
            styles = resolve_body_styles(entries, bodies, self._current_body_ids(), descriptions=descriptions)
            if graph is not None:
                base_colors = graph.body_material_base_colors()
            colors = {index: style['color'] for index, style in styles.items() if 'color' in style}
            opacities = {index: style['opacity'] for index, style in styles.items() if 'opacity' in style}
            from UI.model.component_opacity import effective_body_opacities

            component_opacities = effective_body_opacities(graph, self._current_body_ids(), opacities,
                                                           self._component_opacities)
            if faces:
                face_index = self.face_appearance_index(bodies)
                face_styles = face_index.resolve_styles(faces)
            if cycle:
                from UI.model.component_display_colors import component_display_colors

                component_colors = component_display_colors(self.manager.parametric_graph, self._current_body_ids(),
                                                           len(bodies))
            body_finishes = {index: style['finish'] for index, style in styles.items()
                             if 'finish' in style and index not in component_colors}
            if colors or component_opacities or face_styles or base_colors or component_colors or body_finishes:
                owners = self.body_topology(bodies).owners
            if component_colors:
                active_face_styles = {index: style for index, style in face_styles.items()
                                      if 0 <= index < len(owners) and owners[index] not in component_colors}
            else:
                active_face_styles = face_styles
            if body_finishes or any('finish' in style for style in active_face_styles.values()):
                finish_keys = face_finish_keys(owners, body_finishes, active_face_styles)
        else:
            active_face_styles = face_styles
        face_colors = {index: style['color'] for index, style in active_face_styles.items() if 'color' in style}
        presentation_colors = base_colors | colors | component_colors
        pattern_count = sum('pattern' in entry for entry in faces)
        had_texture = self.appearance_finish_texture is not None
        self.appearance_pattern_warning = None
        if actor is not None and self._body_display_mesh is not None and (finish_keys or had_texture or pattern_count):
            mesh, texture, albedo = self._body_display_mesh, None, None
            if pattern_count:
                try:
                    patterns = self._resolved_patterns(face_index, face_styles)
                    if len(patterns) < pattern_count:
                        self.appearance_pattern_warning = 'Some saved patterns no longer match a flat face.'
                    active_patterns = {index: item for index, item in patterns.items() if index in active_face_styles}
                    mesh, texture, albedo = build_planar_pattern_layer(mesh, finish_keys, active_patterns)
                except ValueError as error:
                    # Keep saved settings and restore ordinary shading rather
                    # than blocking a refresh when later topology changes.
                    self.appearance_pattern_warning = str(error)
            if texture is None:
                mesh, texture = build_finish_layer(self._body_display_mesh, finish_keys)
            if actor.GetMapper().GetInput() is not mesh:
                actor.mapper.SetInputData(mesh)
            self.appearance_finish_texture, self.appearance_albedo_texture = texture, albedo
            self.set_actor_surface_textures(actor, enabled=self._appearance_display_enabled)
        # Either cached display can carry colors removed on the other one.
        has_colors = self._body_display_mesh is not None and self._body_display_mesh.GetCellData().HasArray(COLOR_ARRAY)
        if actor is not None and (presentation_colors or component_opacities or face_colors
                                  or actor is self._colored_actor or has_colors):
            configure_body_coloring(actor, owners, presentation_colors, enabled=self._appearance_display_enabled,
                                    opacities=component_opacities, face_colors=face_colors)
        self._colored_actor = actor if presentation_colors or component_opacities or face_colors else None
        self._presented_component_colors = component_colors
        self._presented_material_colors = base_colors
        self._rendered_body_colors, self._rendered_body_opacities = colors, opacities
        with QtCore.QSignalBlocker(self):
            for (kind, index), item in self.object_rows.items():
                if kind == 'body':
                    self._set_appearance_row(item, colors.get(index), opacities.get(index))

    @property
    def hidden_bodies(self):
        """Effective hidden indices for rendering, picking and display overlays."""
        return self._manually_hidden_bodies | self._component_hidden_bodies

    def _resolve_component_mask(self):
        if not self.hidden_components:
            self._component_hidden_bodies = set()
            return
        from UI.model.component_graph import hidden_component_occurrences

        members = self.manager.project_selection.component_index()[1]
        records, _ = component_projection(self.manager.parametric_graph)
        hidden = hidden_component_occurrences(records, self.hidden_components)
        self._component_hidden_bodies = set().union(*(members.get(key, ()) for key in hidden))

    def _sync_component_eye(self, item):
        identity = item.data(0, self.COMPONENT_ROLE)[0]
        item.setCheckState(0, QtCore.Qt.Unchecked if identity in self.hidden_components else QtCore.Qt.Checked)
        active = getattr(self.manager, 'active_component_occurrence', None) == identity
        hints = [item.text(0)]
        if details := item.data(0, self.COMPONENT_DETAILS_ROLE):
            number, description, source = details
            if number:
                hints.append(f"{self._translate('Part Number')}: {number}")
            if description:
                hints.append(description)
            if source:
                hints.append(self._translate('External source: {name} · pinned {revision}').format(
                    name=source[0], revision=source[1]))
        hints.append(self._translate('Active component for new solid primitives (root XYZ).' if active
                                     else 'Component visibility does not change the visibility settings of its bodies.'))
        item.setToolTip(0, '<qt>' + '<br>'.join(escape(s).replace('\n', '<br>') for s in hints) + '</qt>')

    def _derive_hint(self, item):
        name, revision = item.data(0, self.DERIVE_SOURCE_ROLE)
        return self._translate('Derive source: {name} · pinned {revision}').format(name=name, revision=revision)

    def _sync_body_gate_hint(self, item, index):
        hints = [item.text(0)]
        if index in self._component_hidden_bodies:
            hints.append(self._translate('Hidden by its component. This eye controls the individual body setting.'))
        if item.data(0, self.DERIVE_SOURCE_ROLE):
            hints.append(self._derive_hint(item))
        if color := item.data(0, self.APPEARANCE_ROLE):
            hints.append(self._translate('Appearance {color}').format(color=color.upper()))
        if (opacity := item.data(0, self.OPACITY_ROLE)) is not None:
            hints.append(self._translate('{value}% opacity').format(value=opacity))
        item.setToolTip(0, '<qt>' + '<br>'.join(map(escape, hints)) + '</qt>')

    def _set_component_visibility(self, item, visible):
        identity = item.data(0, self.COMPONENT_ROLE)[0]
        if visible:
            self.hidden_components.discard(identity)
        else:
            self.hidden_components.add(identity)
        self._resolve_component_mask()
        for (kind, index), row in self.object_rows.items():
            if kind == 'body':
                self._sync_body_gate_hint(row, index)

    def _visible_subset(self, shown):
        # Toggling the same eye to compare two views is common. Keep just
        # one subset and its VTK picking identity, never a mesh per body.
        source = self._body_mesh
        cached = self._last_visibility_mesh
        key = source.GetMTime(), shown.tobytes()
        if (cached and cached[0] is source and cached[1] == key
                and cached[2].GetMeshMTime() == cached[3]):
            return cached[2]
        if cached and (locators := getattr(self.manager, '_hover_locators', None)) is not None:
            locators.discard(cached[2])
        self._last_visibility_mesh = None
        mesh = visible_triangles(source, shown)
        if mesh is not None and mesh.GetActualMemorySize() <= 256 * 1024:
            self._last_visibility_mesh = source, key, mesh, mesh.GetMeshMTime()
        return mesh

    def _set_body_display_mesh(self, mesh):
        """Keep the two unchanged mapper inputs warm across repeated toggles."""
        self._body_display_mesh = mesh
        actor = self._body_actor
        mapper = actor.mapper
        if mapper.GetInput() is mesh:
            return
        pair = self._visibility_mappers
        self._visibility_mappers = None
        # Only the bounded dense subset gets a second mapper. Clipping and
        # custom scalar/texture state stay with the caller's current mapper.
        if (self._last_visibility_mesh is not None and not mapper.GetNumberOfClippingPlanes()
                and not mapper.GetScalarVisibility() and self.appearance_finish_texture is None):
            if pair is not None:
                full, subset, full_stamp, subset_stamp = pair
                if ((mapper is full or mapper is subset)
                        and full.GetMTime() == full_stamp and subset.GetMTime() == subset_stamp):
                    target = full if mesh is self._body_mesh else subset
                    if target.GetInput() is not mesh:
                        target.SetInputData(mesh)
                    actor.mapper = target
                    self._visibility_mappers = full, subset, full.GetMTime(), subset.GetMTime()
                    return
            if mapper.GetInput() is self._body_mesh and mesh is self._last_visibility_mesh[2]:
                subset = mapper.copy()
                subset.SetInputData(mesh)
                actor.mapper = subset
                self._visibility_mappers = mapper, subset, mapper.GetMTime(), subset.GetMTime()
                return
        mapper.SetInputData(mesh)

    def _apply_body_visibility(self):
        import numpy as np
        self._resolve_component_mask()
        if (thread_scene := getattr(self.manager, 'thread_scene', None)) is not None:
            thread_scene.set_hidden(self.hidden_bodies)
        if self._body_actor is None or self._body_mesh is None:
            return
        if not self.hidden_bodies:
            self._set_body_display_mesh(self._body_mesh)
            self._body_actor.SetVisibility(True)
        else:
            bodies = list(self.manager.current_part.solids())
            shown = self.body_topology(bodies).shown_faces(len(bodies), self.hidden_bodies)
            if not np.any(shown):
                self._body_actor.SetVisibility(False)
            else:
                mesh = self._visible_subset(shown)
                if mesh is None:
                    mesh = self.manager._face_cache.extract(self._body_mesh, np.flatnonzero(shown))
                if mesh.n_cells:
                    self._set_body_display_mesh(mesh)
                self._body_actor.SetVisibility(bool(mesh.n_cells))
        self._update_body_coloring()
        self.manager.retain_visible_body_selection(self._body_actor)
        self._sync_component_origin_scene()
