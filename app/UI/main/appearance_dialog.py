"""The Design workspace Appearance panel and its transient body-paint session."""
from PySide6 import QtCore, QtGui, QtWidgets
import pyvista as pv

from UI.main.appearance_favorites import AppearanceFavorites, favorite_key
from UI.main.appearance_swatch_dialog import AppearanceSwatchDialog
from UI.main.face_image_editor import FaceImageEditor
from UI.main.face_pattern_editor import FacePatternEditor
from UI.main.texture_placement_session import TexturePlacementSession
from UI.main.texture_assignment_review import open_texture_assignment_review
from UI.main.fold_route_overlay import FoldRouteOverlay
from UI.model.fold_texture_chain import (MAX_FOLD_TARGETS, fold_route_segments, plan_fold_texture_chain,
                                         prepare_fold_texture_chain)
from UI.model.aligned_texture_batch import MAX_ALIGNED_TARGETS, plan_aligned_texture_batch, prepare_aligned_texture_batch
from UI.model.texture_assignments import (aligned_texture_recipe, drop_texture_assignments, folded_texture_recipe, texture_assignments,
                                          transfer_texture_assignment)
from UI.model.appearance_finish import FINISH_KEYS, finish_key
from UI.model.appearance_draft_history import AppearanceDraftHistory
from UI.model.component_appearance import visible_appearance_at_body, visible_component_appearance
from UI.model.appearance_identity import validate_swatch_id
from UI.model.appearance_palette import (
    new_swatch_id, remove_appearance_asset, remove_appearance_swatch, replace_applied_color,
    swatch_index, unique_swatch_name, update_appearance_asset_links,
)
from UI.model.face_appearance import clear_body_face_appearances, replace_face_appearance_color
from UI.model.texture_map_review import review_texture_map, texture_map_editor, texture_map_targets_current
from UI.model.body_override_review import body_override_targets_current, remove_body_overrides
from UI.model.face_override_review import face_override_targets_current, remove_face_overrides
from UI.model.body_appearance import (
    DEFAULT_BODY_COLOR, edit_body_appearances, resolve_body_appearances, resolve_body_styles, validate_appearance_color,
)


PALETTE = (
    ('Metal', 'Satin aluminum', '#b8c2c9'), ('Metal', 'Brushed steel', '#89959e'),
    ('Metal', 'Graphite', '#444b55'), ('Metal', 'Copper', '#bc7652'),
    ('Metal', 'Brass', '#bf9e59'), ('Plastic', 'Ivory', '#ebe6d9'),
    ('Plastic', 'Crimson', '#b62f3f'), ('Plastic', 'Orange', '#ec8236'),
    ('Plastic', 'Ocean blue', '#4076ad'), ('Plastic', 'Forest green', '#43856e'),
    ('Plastic', 'Violet', '#805da4'), ('Plastic', 'Charcoal', '#383b42'),
    ('Matte', 'Terracotta', '#ac6149'), ('Matte', 'Slate', '#71798c'),
    ('Matte', 'Sand', '#cfbc98'), ('Matte', 'Mint', '#83b6a9'),
)
COLOR_ROLE = QtCore.Qt.UserRole + 1
PRESET_ROLE = COLOR_ROLE + 2
ASSET_ROLE = COLOR_ROLE + 3
FINISH_ROLE = COLOR_ROLE + 4
BUILTIN_NAME_ROLE = COLOR_ROLE + 5
BUILTIN_SEARCH_ROLE = COLOR_ROLE + 6
COLOR_MIME = 'application/x-fluentcad-appearance-rgb'
DEFAULT_SWATCH = b'default'
ASSET_PREFIX = b'asset:'
FINISH_PREFIX = b'finish:'


def swatch_icon(color, *, size=20):
    pixmap = QtGui.QPixmap(size * 2, size * 2)
    pixmap.setDevicePixelRatio(2.)
    pixmap.fill(QtCore.Qt.transparent)
    painter = QtGui.QPainter(pixmap)
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    fill = QtGui.QColor(color)
    painter.setPen(QtGui.QPen(fill.darker(165), .75))
    painter.setBrush(fill)
    painter.drawRoundedRect(QtCore.QRectF(1.5, 1.5, size - 3., size - 3.), 3., 3.)
    painter.end()
    return QtGui.QIcon(pixmap)


class SwatchList(QtWidgets.QListWidget):
    """Only explicit color drags leave the palette; no model items are moved."""

    def __init__(self, accessible_name, parent=None):
        super().__init__(parent)
        self.setAccessibleName(accessible_name)
        self.setAlternatingRowColors(True)
        self.setDragEnabled(True)
        self.setIconSize(QtCore.QSize(20, 20))

    def add_swatch(self, label, color, detail=''):
        item = QtWidgets.QListWidgetItem(swatch_icon(color), label, self)
        item.setData(COLOR_ROLE, color)
        item.setToolTip(f'{label} · {color.upper()}' + (f' · {detail}' if detail else ''))
        return item

    def startDrag(self, _actions):
        item = self.currentItem()
        if item is None:
            return
        color = item.data(COLOR_ROLE)
        if not color:
            return
        mime = QtCore.QMimeData()
        identity = item.data(ASSET_ROLE)
        if identity:
            data = ASSET_PREFIX + identity.encode('ascii')
        elif item.data(PRESET_ROLE) == 'default':
            data = DEFAULT_SWATCH
        elif (finish := item.data(FINISH_ROLE)) is not None:
            roughness, metalness = finish_key(finish)
            data = FINISH_PREFIX + f'{color}:{roughness}:{metalness}'.encode('ascii')
        else:
            data = color.encode('ascii')
        mime.setData(COLOR_MIME, data)
        drag = QtGui.QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(swatch_icon(color, size=30).pixmap(30, 30))
        drag.setHotSpot(QtCore.QPoint(15, 15))
        drag.exec(QtCore.Qt.CopyAction)


class AppearanceDialog(QtWidgets.QDialog):
    kind = 'appearance'
    result_shape = None

    def __init__(self, owner, initial=(), *, initial_faces=(), initial_components=()):
        super().__init__(owner.window)
        self.owner = owner
        self.favorites = AppearanceFavorites(getattr(owner, 'settings', None))
        self.manager = owner.action_manager
        self.browser = owner.model_browser
        self.part = self.manager.current_part
        self.graph = self.manager.parametric_graph
        self.documents = getattr(owner, 'documents', None)
        self.document = getattr(self.documents, 'current', None)
        self.active_occurrence = getattr(self.manager, 'active_component_occurrence', None)
        self.bodies = list(self.part.solids())
        self.names = self.browser._current_body_ids()
        self.face_owners = self.browser.body_topology(self.bodies).owners
        self.original = self.browser.body_appearance_snapshot()
        self.draft = self.browser.body_appearance_snapshot()
        self.original_faces = self.browser.face_appearance_snapshot()
        self.faces = self.browser.face_appearance_snapshot()
        self.face_targets = {index for index in initial_faces if self._body_from_face(index) is not None}
        self._body_targets = set()
        self._component_mode = bool(initial_components)
        self._face_mode = bool(self.face_targets) and not self._component_mode
        self.component_targets = set(initial_components)
        self.translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
        self.original_palette = self.browser.appearance_palette_snapshot()
        self.palette = self.browser.appearance_palette_snapshot()
        self.preview_history = AppearanceDraftHistory(self.draft, self.faces, self.palette)
        self.targets = set(index for index in initial if 0 <= index < len(self.bodies))
        self._body_targets = self.targets
        if self._face_mode:
            self.targets = self.face_targets
        elif self._component_mode:
            self.targets = self.component_targets
        self.drop_surfaces = {}
        self.visibility_connected = False
        self.previous_highlights = []
        self.face_outline = None
        self.drop_outline = None
        self.drop_outline_faces = frozenset()
        self.texture_placement = TexturePlacementSession(self)
        self._texture_map_review = None
        self.selected_color = DEFAULT_BODY_COLOR
        self.selected_swatch = None
        self.selected_finish = None
        self.selected_default = False
        self.setWindowTitle(self.translate('Appearance'))
        self.setProperty('anchorUnderCube', True)
        self._build_ui()
        self._populate_library()
        self._update_design()
        self._sync_targets()
        if self.browser.appearance_pattern_warning:
            self._status(self.browser.appearance_pattern_warning)

    def _build_ui(self):
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(2, 4, 2, 4)
        layout.setSpacing(5)
        form = QtWidgets.QFormLayout()
        self.scope = QtWidgets.QComboBox()
        self.scope.addItems(tuple(map(self.translate, ('Bodies', 'Faces', 'Components'))))
        self.scope.setCurrentIndex(2 if self._component_mode else int(self._face_mode))
        self.scope.setAccessibleName('Appearance scope')
        self.scope.currentIndexChanged.connect(self._change_scope)
        form.addRow('Apply to:', self.scope)
        self.targets_label = QtWidgets.QLabel()
        self.targets_label.setTextFormat(QtCore.Qt.PlainText)
        self.targets_label.setWordWrap(True)
        self.targets_label.setAccessibleName('Appearance targets')
        form.addRow('Selection:', self.targets_label)
        layout.addLayout(form)

        self.hint = QtWidgets.QLabel()
        self.hint.setWordWrap(True)
        self.hint.setForegroundRole(QtGui.QPalette.PlaceholderText)
        layout.addWidget(self.hint)
        color_row = QtWidgets.QHBoxLayout()
        self.color = QtWidgets.QLineEdit(DEFAULT_BODY_COLOR.upper())
        self.color.setMaxLength(7)
        self.color.setAccessibleName('Custom color in hexadecimal')
        self.color.textChanged.connect(self._input_color_changed)
        self.color.returnPressed.connect(self.apply_color)
        self.color_button = QtWidgets.QToolButton()
        self.color_button.setAccessibleName('Pick custom appearance color')
        self.color_button.setToolTip('Pick a custom color')
        self.color_button.clicked.connect(self._choose_custom_color)
        self.color.setMinimumWidth(60)
        self.color.setMaximumWidth(76)
        color_row.setSpacing(4)
        color_row.addWidget(self.color)
        color_row.addWidget(self.color_button)
        self.apply_button = QtWidgets.QPushButton('Apply')
        self.apply_button.setAccessibleName('Apply appearance to selected bodies')
        self.apply_button.clicked.connect(self.apply_color)
        self.reset_button = QtWidgets.QPushButton('Reset')
        self.reset_button.setToolTip('Remove appearance overrides from selected bodies')
        self.reset_button.clicked.connect(lambda: self._paint(self.targets, None))
        color_row.addWidget(self.apply_button, 1)
        color_row.addWidget(self.reset_button)
        layout.addLayout(color_row)
        self.color_source = QtWidgets.QLabel()
        self.color_source.setWordWrap(True)
        self.color_source.setTextFormat(QtCore.Qt.PlainText)
        self.color_source.hide()
        layout.addWidget(self.color_source)
        self.clear_faces = QtWidgets.QCheckBox('Also clear individual face colors')
        self.clear_faces.setToolTip(self.translate('Paint the whole body without keeping individual face colors.'))
        self.clear_faces.toggled.connect(self._refresh_reset)
        layout.addWidget(self.clear_faces)

        pattern_row = QtWidgets.QGridLayout()
        self.pattern_button = QtWidgets.QPushButton(self.translate('Pattern…'))
        self.pattern_button.setToolTip(self.translate('Set face pattern…'))
        self.pattern_button.clicked.connect(self._edit_pattern)
        self.remove_pattern_button = QtWidgets.QPushButton(self.translate('Remove pattern'))
        self.remove_pattern_button.clicked.connect(lambda: self._preview_pattern(None))
        self.image_pattern_button = QtWidgets.QPushButton(self.translate('Image…'))
        self.image_pattern_button.setToolTip(self.translate('Image Texture…'))
        self.image_pattern_button.clicked.connect(self._edit_image_pattern)
        pattern_row.addWidget(self.pattern_button, 0, 0)
        pattern_row.addWidget(self.image_pattern_button, 0, 1)
        pattern_row.addWidget(self.remove_pattern_button, 1, 0)
        self.texture_assignments_button = QtWidgets.QPushButton(self.translate('Textures…'))
        self.texture_assignments_button.setAccessibleName(self.translate('Texture Assignments'))
        self.texture_assignments_button.setToolTip(self.translate('Review assigned and lost face textures.'))
        self.texture_assignments_button.clicked.connect(self._review_texture_assignments)
        pattern_row.addWidget(self.texture_assignments_button, 1, 1)
        pattern_row.setColumnStretch(0, 1)
        pattern_row.setColumnStretch(1, 1)
        layout.addLayout(pattern_row)
        self.image_pattern_editor = FaceImageEditor(self.manager.document_units, self, translate=self.translate)
        self.image_pattern_editor.accepted.connect(self._apply_image_pattern)
        self.image_pattern_editor.cancelled.connect(self.texture_placement.cancel)
        self.image_pattern_editor.cancelled.connect(self.image_pattern_editor.hide)
        self.image_pattern_editor.pick_requested.connect(self.texture_placement.start)
        self.image_pattern_editor.hide()
        layout.addWidget(self.image_pattern_editor)
        self.pattern_editor = FacePatternEditor(self.manager.document_units, self, translate=self.translate)
        self.pattern_editor.cancelled.connect(self.texture_placement.cancel)
        self.pattern_editor.pick_requested.connect(self.texture_placement.start)
        self.pattern_editor.accepted.connect(self._apply_procedural_pattern)
        self.pattern_editor.cancelled.connect(self.pattern_editor.hide)
        self.pattern_editor.hide()
        layout.addWidget(self.pattern_editor)

        design_heading = QtWidgets.QHBoxLayout()
        design_heading.addWidget(QtWidgets.QLabel('In This Design'), 1)
        self.save_color_button = QtWidgets.QToolButton()
        self.save_color_button.setText('+')
        self.save_color_button.setAccessibleName('Save Color to Design')
        self.save_color_button.setToolTip('Save the current color in this design')
        self.save_color_button.clicked.connect(self._save_custom_swatch)
        design_heading.addWidget(self.save_color_button)
        layout.addLayout(design_heading)
        self.in_design = SwatchList('Colors in this design', self)
        self.in_design.setMaximumHeight(104)
        self.in_design.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.in_design.customContextMenuRequested.connect(self._show_swatch_menu)
        layout.addWidget(self.in_design)

        library_heading = QtWidgets.QHBoxLayout()
        library_heading.addWidget(QtWidgets.QLabel('Library'))
        self.library_source = QtWidgets.QComboBox()
        self.library_source.setAccessibleName('Appearance library source')
        self.library_source.addItems(tuple(map(self.translate, ('All Colors', 'Favorites'))))
        self.library_source.setVisible(self.favorites.available)
        self.library_source.currentIndexChanged.connect(self._populate_library)
        library_heading.addWidget(self.library_source)
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText('Search colors')
        self.search.setAccessibleName('Search appearance library')
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter_library)
        self.search.textEdited.connect(self._queue_library_result_visibility)
        library_heading.addWidget(self.search, 1)
        layout.addLayout(library_heading)
        self.library = SwatchList('Appearance library', self)
        self.library.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.library.customContextMenuRequested.connect(lambda point: self._show_swatch_menu(point, library=True))
        self.library.setMinimumHeight(80)
        self.library.setMaximumHeight(105)
        layout.addWidget(self.library)
        self.empty_library = QtWidgets.QLabel('No colors match your search.')
        self.empty_library.hide()
        layout.addWidget(self.empty_library)
        for swatches in (self.library, self.in_design):
            swatches.itemClicked.connect(self._choose_swatch)
            swatches.itemActivated.connect(self._apply_swatch)

        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.message.setAccessibleName('Appearance status')
        self.message.hide()
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.undo_preview = self.buttons.addButton('↶', QtWidgets.QDialogButtonBox.ActionRole)
        self.redo_preview = self.buttons.addButton('↷', QtWidgets.QDialogButtonBox.ActionRole)
        for button, redo in ((self.undo_preview, False), (self.redo_preview, True)):
            action = self.translate('Redo Preview' if redo else 'Undo Preview')
            button.setToolTip(action)
            button.setAccessibleName(action)
            button.setMaximumWidth(42)
            button.setAutoDefault(False)
            button.clicked.connect(lambda _checked=False, forward=redo: self.step_preview(redo=forward))
        self._sync_preview_history()
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setText('Done')
        for button in self.findChildren(QtWidgets.QPushButton):
            button.setAutoDefault(False)
        layout.addWidget(self.buttons)

    def _builtin_label(self, text):
        key = f'Appearance swatch: {text}'
        translated = self.translate(key)
        return text if translated == key else translated

    def _populate_library(self):
        self.library.clear()
        if self.library_source.currentIndex() == 1:
            section = self.translate('Favorites')
            for item in self.favorites.load():
                swatch = self.library.add_swatch(item['name'], item['color'], section)
                swatch.setData(PRESET_ROLE, 'favorite')
                self._show_swatch_finish(swatch, item.get('finish'))
        else:
            for section, label, color in PALETTE:
                item = self.library.add_swatch(self._builtin_label(label), color, self._builtin_label(section))
                item.setData(PRESET_ROLE, section)
                item.setData(BUILTIN_NAME_ROLE, label)
                item.setData(BUILTIN_SEARCH_ROLE, f'{section} {label}')
        self._filter_library(self.search.text())

    def _filter_library(self, value):
        terms = value.casefold().split()
        visible = 0
        for index in range(self.library.count()):
            item = self.library.item(index)
            searchable = ' '.join((item.toolTip(), item.data(BUILTIN_SEARCH_ROLE) or '')).casefold()
            matches = all(word in searchable for word in terms)
            item.setHidden(not matches)
            visible += matches
        self.empty_library.setText(self.translate(
            'No favorite appearances yet.' if self.library_source.currentIndex() == 1 and not self.library.count()
            else 'No colors match your search.'))
        self.empty_library.setVisible(not visible)

    def _queue_library_result_visibility(self, value):
        if value.strip():
            QtCore.QTimer.singleShot(0, self, self._show_first_library_result)

    def _show_first_library_result(self):
        # The library is inside the operation panel's scroll area. On a
        # short viewport the search box can be visible while every matching
        # drag target is below the clipped area. Scroll only for live user
        # search, not when rebuilding previews or opening a saved appearance.
        if not (self.search.hasFocus() and self.search.text().strip() and self.library.isVisible()):
            return
        first = next((self.library.item(i) for i in range(self.library.count())
                      if not self.library.item(i).isHidden()), None)
        if first is None:
            return
        scroll = getattr(self.owner, 'operation_scroll', None)
        contents = scroll.widget() if isinstance(scroll, QtWidgets.QScrollArea) else None
        if contents is None or not contents.isAncestorOf(self.library):
            return
        self.library.scrollToItem(first, QtWidgets.QAbstractItemView.EnsureVisible)
        row_end = self.library.visualItemRect(first).bottomLeft()
        position = self.library.viewport().mapTo(contents, row_end)
        scroll.ensureVisible(position.x(), position.y(), 0, 4)

    def _update_design(self):
        self.in_design.clear()
        counts = {}
        bodies = resolve_body_styles(self.draft, self.bodies, self.names)
        faces = self.browser.face_appearance_index(self.bodies).resolve_styles(self.faces) if self.faces else {}
        for mode, styles in enumerate((bodies, faces)):
            for style in styles.values():
                if 'color' in style:
                    counts.setdefault(style.get('swatch', style['color']), [0, 0])[mode] += 1
        default = self.in_design.add_swatch('Default', DEFAULT_BODY_COLOR, 'Model default')
        default.setData(PRESET_ROLE, 'default')
        labels = {color: name for _, name, color in PALETTE}
        for entry in self.palette:
            color = entry['color']
            identity = entry.get('id')
            body_count, face_count = counts.pop(identity or color, (0, 0))
            item = self.in_design.add_swatch(entry['name'], color, self._usage_label(body_count, face_count))
            item.setData(PRESET_ROLE, 'asset' if identity else 'saved')
            if identity:
                item.setData(ASSET_ROLE, identity)
                self._show_swatch_finish(item, entry.get('finish'))
        for color, (body_count, face_count) in sorted(counts.items()):
            self.in_design.add_swatch(labels.get(color, color.upper()), color, self._usage_label(body_count, face_count))
        self.in_design.setFixedHeight(max(30, min(74, 6 + self.in_design.count() * 23)))
        self._refresh_reset()

    def _show_swatch_finish(self, item, finish):
        if finish is not None:
            item.setData(FINISH_ROLE, finish)
            roughness, metalness = finish_key(finish)
            label = self.translate('Roughness {roughness}% · Metalness {metalness}%')
            item.setToolTip(f"{item.toolTip()} · {label.format(roughness=roughness, metalness=metalness)}")

    def _resolved_faces(self):
        return self.browser.face_appearance_index(self.bodies).resolve(self.faces) if self.faces else {}

    def _usage_label(self, bodies, faces):
        if faces:
            detail = self.translate('Faces: {count}').format(count=faces)
            if bodies:
                detail = self.translate('Bodies: {count}').format(count=bodies) + ' · ' + detail
            return detail
        return self.translate('1 body' if bodies == 1 else '{count} bodies').format(count=bodies)

    def _component_witnesses(self, occurrences):
        if not occurrences or not self._current_scene():
            return ()
        witnesses = []
        for occurrence in sorted(occurrences):
            if self.active_occurrence not in (None, occurrence):
                return ()
            target = visible_component_appearance(self.graph, occurrence, self.browser.hidden_bodies)
            if target is None or len(self.names) != len(self.bodies) or (
                    tuple(self.names[index] for index in target.indices) != target.body_ids):
                return ()
            witnesses.append((occurrence, target))
        return tuple(witnesses)

    @staticmethod
    def _component_bodies(witnesses):
        return {body for _, target in witnesses for body in target.indices}

    def _body_targets_for_scope(self):
        return (self._component_bodies(self._component_witnesses(self.targets))
                if self._component_mode else self.targets)

    def _refresh_reset(self):
        colors = self._resolved_faces() if self._face_mode else resolve_body_appearances(self.draft, self.bodies, self.names)
        targets = self._body_targets_for_scope()
        clear_faces = (not self._face_mode and self.clear_faces.isChecked()
                       and self.faces != clear_body_face_appearances(self.faces, self.names, targets))
        self.reset_button.setEnabled(clear_faces or any(index in colors for index in targets))
        self.pattern_button.setVisible(self._face_mode)
        self.remove_pattern_button.setVisible(self._face_mode)
        self.texture_assignments_button.setVisible(self._face_mode)
        self.texture_assignments_button.setEnabled(any('pattern' in row for row in self.faces))
        self.pattern_button.setEnabled(bool(self.targets))
        self.image_pattern_button.setVisible(self._face_mode)
        self.image_pattern_button.setEnabled(bool(self.targets))
        for editor in (self.image_pattern_editor, self.pattern_editor):
            if not self._face_mode or editor.review_targets != self.targets:
                if self.texture_placement.active_for(editor):
                    self.texture_placement.cancel()
                editor.hide()
        styles = self.browser.face_appearance_index(self.bodies).resolve_styles(self.faces) if self._face_mode else {}
        self.remove_pattern_button.setEnabled(any('pattern' in styles.get(index, {}) for index in self.targets))

    def _sync_preview_history(self):
        self.undo_preview.setEnabled(self.preview_history.can_undo)
        self.redo_preview.setEnabled(self.preview_history.can_redo)

    def _groups_current(self, groups):
        return not groups or self._component_witnesses([occurrence for occurrence, _ in groups]) == groups

    def _frame_targets_current(self, frame):
        if not self._current_scene():
            return False
        if not self._groups_current(frame.groups):
            self._status('Show all bodies of each reviewed component before applying Appearance.')
            return False
        if frame.face_removals and not face_override_targets_current(
                self.browser.face_appearance_index(self.bodies), frame.face_removals, self.browser.hidden_bodies):
            self._status('Show all reviewed faces before removing their appearance overrides.')
            return False
        if frame.body_removals and not body_override_targets_current(
                self.bodies, self.names, frame.body_removals, self.browser.hidden_bodies):
            self._status('Show all reviewed bodies before removing their appearance overrides.')
            return False
        if frame.texture_edits and not texture_map_targets_current(
                self.browser.face_appearance_index(self.bodies), frame.texture_edits, self.browser.hidden_bodies):
            self._status('Show all reviewed faces before applying texture map changes.')
            return False
        return True

    def _show_appearance_frame(self, frame):
        if not self._frame_targets_current(frame):
            return False
        self.browser.preview_appearance(bodies=frame.bodies, faces=frame.faces)
        self.draft, self.faces, self.palette = frame.bodies, frame.faces, frame.palette
        return True

    def _record_preview(self, *, bodies=None, faces=None, palette=None, groups=None, face_removals=None, body_removals=None, texture_edits=None):
        try:
            changed = self.preview_history.publish(
                self.draft if bodies is None else bodies, self.faces if faces is None else faces,
                self.palette if palette is None else palette, self._show_appearance_frame,
                groups=groups, face_removals=face_removals, body_removals=body_removals, texture_edits=texture_edits)
        except (RuntimeError, ValueError) as error:
            self._status(str(error))
            return False
        self._sync_preview_history()
        return changed

    def step_preview(self, *, redo=False):
        try:
            if not self.preview_history.step(self._show_appearance_frame, redo=redo):
                return False
        except (RuntimeError, ValueError) as error:
            self._status(str(error))
            return False
        if self.selected_swatch is not None:
            asset = self._asset(self.selected_swatch)
            if asset is None:
                self._choose_color_source(self.selected_color)
            else:
                self._choose_color_source(asset['color'], identity=self.selected_swatch)
        self.image_pattern_editor.hide()
        self.pattern_editor.hide()
        self._update_design()
        self._refresh_reset()
        self._sync_preview_history()
        self._status('Preview changed. Select Done to keep it.')
        return True

    def preview_remove_body_overrides(self, review, groups):
        if not self._current_scene() or self._face_mode or not self._groups_current(groups):
            return False
        eligible = self._body_targets_for_scope()
        if any(target.index not in eligible for target in review):
            return False
        try:
            bodies = remove_body_overrides(self.bodies, self.names, self.draft, review, self.browser.hidden_bodies)
        except ValueError as error:
            self._status(str(error))
            return False
        current = self.preview_history.current
        targets = {target.index: target for target in current.body_removals}
        targets.update((target.index, target) for target in review)
        witnesses = tuple(sorted({**dict(current.groups), **dict(groups)}.items()))
        if not self._record_preview(bodies=bodies, groups=witnesses,
                                    body_removals=tuple(targets[index] for index in sorted(targets))):
            return False
        self._update_design()
        self._refresh_reset()
        self._status('Inherited appearance preview. Select Done to remove the local overrides.')
        return True

    def preview_remove_face_overrides(self, review):
        if not self._current_scene() or not self._face_mode:
            return False
        try:
            faces = remove_face_overrides(self.browser.face_appearance_index(self.bodies), self.faces,
                                          review, self.browser.hidden_bodies)
        except ValueError as error:
            self._status(str(error))
            return False
        targets = {target.index: target for target in self.preview_history.current.face_removals}
        targets.update((target.index, target) for target in review)
        if not self._record_preview(faces=faces, face_removals=tuple(targets[index] for index in sorted(targets))):
            return False
        self._update_design()
        self._refresh_reset()
        self._status('Inherited appearance preview. Select Done to remove the local overrides.')
        return True

    def _preview_pattern(self, pattern, *, texture_review=None):
        if not self._current_scene():
            self._status('The model changed. Reopen Appearance to refresh the selection.')
            return False
        if not self._face_mode or any(self._body_from_face(face) is None for face in self.targets):
            self._status('Select visible faces in the current view.')
            return False
        try:
            index = self.browser.face_appearance_index(self.bodies)
            if texture_review is not None:
                if self.targets != {texture_review.face}:
                    raise ValueError('The selected texture changed. Reopen Texture Map Controls.')
                texture_map_editor(index, self.faces, texture_review, self.browser.hidden_bodies)
            targets = self.targets if pattern is not None else self.targets & {
                face for face, style in index.resolve_styles(self.faces).items() if 'pattern' in style}
            draft = index.edit_pattern(self.faces, targets, pattern)
            if pattern is not None:
                self.browser.preflight_face_patterns(draft)
        except (ValueError, RuntimeError) as error:
            self._status(str(error))
            return False
        edits = None
        if texture_review is not None:
            records = {review.face: review for review in self.preview_history.current.texture_edits}
            records[texture_review.face] = texture_review
            edits = tuple(records[face] for face in sorted(records))
        if draft != self.faces and not self._record_preview(faces=draft, texture_edits=edits):
            return False
        self._refresh_reset()
        self._status(self.browser.appearance_pattern_warning or 'Pattern preview. Select Done to keep it.')
        return True

    def _pattern_inputs(self):
        if not self._current_scene() or not self._face_mode or not self.targets:
            raise ValueError('Select visible faces in the current view.')
        if any(self._body_from_face(face) is None for face in self.targets):
            raise ValueError('Select visible faces in the current view.')
        index = self.browser.face_appearance_index(self.bodies)
        frames = [index.pattern_frame(face) for face in sorted(self.targets)]
        charts = [frame for frame in frames if getattr(frame, 'mapping', None) is not None]
        same = len(charts) == len(frames) and len({frame.mapping for frame in charts}) == 1
        chart = min(charts, key=lambda frame: frame.width) if same else None
        styles = index.resolve_styles(self.faces)
        selected = [styles.get(face, {}).get('pattern') for face in sorted(self.targets)]
        seed = selected[0] if all(pattern == selected[0] for pattern in selected) else None
        extent = min(self.part.faces()[face].bounding_box().diagonal for face in self.targets)
        full = bool(chart and all(frame.full and frame.can_repeat_seam for frame in charts))
        full_meridian = bool(full and all(getattr(frame, 'full_meridian', False) for frame in charts))
        return seed, extent, chart, full, full_meridian

    def _texture_face_label(self, face):
        owner = int(self.face_owners[face])
        item = self.browser.object_rows.get(('body', owner))
        label = self.translate('Face {number}').format(number=face + 1)
        return f'{item.text(0)} / {label}' if item is not None else label

    def _review_texture_assignments(self):
        self.texture_placement.cancel()
        if not self._current_scene() or not self._face_mode:
            return False
        before = self.faces
        target = next(iter(self.targets)) if len(self.targets) == 1 else None
        if target is not None and self._body_from_face(target) is None:
            target = None
        previous_targets = frozenset(self.targets)
        batch = (tuple(sorted(previous_targets))
                 if 2 <= len(previous_targets) <= MAX_ALIGNED_TARGETS
                 and all(self._body_from_face(face) is not None for face in previous_targets) else ())
        index = self.browser.face_appearance_index(self.bodies)
        rows = texture_assignments(index, before)
        if not rows:
            return False
        def can_align(assignment):
            if not self._current_scene() or self.faces != before or self.targets != previous_targets:
                return False
            try:
                hidden = self.browser.hidden_bodies
                if batch:
                    plan_aligned_texture_batch(index, before, assignment.key, batch,
                                               hidden_bodies=hidden, replace_existing=True)
                else:
                    aligned_texture_recipe(index, assignment, target, hidden)
            except (ValueError, RuntimeError):
                return False
            return True

        def can_fold(assignment):
            if not self._current_scene() or self.faces != before or self.targets != previous_targets:
                return False
            try:
                folded_texture_recipe(index, assignment, target, self.browser.hidden_bodies)
            except (ValueError, RuntimeError):
                return False
            return True

        def fold_chain(assignment):
            if not self._current_scene() or self.faces != before or self.targets != previous_targets:
                return ()
            try:
                _, source, plan = plan_fold_texture_chain(
                    index, before, assignment.key, batch, hidden_bodies=self.browser.hidden_bodies, replace_existing=True,
                )
            except (ValueError, RuntimeError):
                return ()
            return (source, *(face for face, _ in plan))

        offers_chain = 2 <= len(batch) <= MAX_FOLD_TARGETS
        overlay = FoldRouteOverlay(self.manager.plotter) if offers_chain else None

        def preview_route(route):
            if not route or not self._current_scene() or self.targets != previous_targets or self.faces != before:
                overlay.clear()
                return
            try:
                segments = fold_route_segments(index, route, self.browser.hidden_bodies)
            except (ValueError, RuntimeError):
                overlay.clear()
                return
            overlay.show(segments)

        try:
            decision = open_texture_assignment_review(
                self.owner, rows, target, self._texture_face_label, parent=self, translate=self.translate,
                can_align=can_align, aligned_targets=batch, can_fold=can_fold if target is not None else None,
                fold_chain=fold_chain if offers_chain else None,
                route_preview=preview_route if overlay is not None else None,
                visibility_signal=self.browser.body_visibility_changed if overlay is not None else None,
            )
        finally:
            if overlay is not None:
                overlay.clear()
        if decision is None:
            return False
        if (not self._current_scene() or not self._face_mode or self.faces != before
                or previous_targets != self.targets):
            self._status('The model or selected texture changed. Reopen Texture Assignments.')
            return False
        texture_edits = None
        try:
            if decision.action == 'select':
                match = next(row for row in rows if row.key == decision.keys[0])
                if match.face is None or self._body_from_face(match.face) is None:
                    raise ValueError('Show the body before selecting its textured face.')
                self._select_canvas_target(match.face, QtCore.Qt.NoModifier)
                return True
            if decision.action == 'remove':
                draft = drop_texture_assignments(before, decision.keys)
            else:
                keep_alignment = decision.action == 'copy_aligned'
                across_fold = decision.action == 'copy_fold'
                chain_requested = decision.action == 'copy_fold_chain'
                hidden = self.browser.hidden_bodies
                if chain_requested:
                    draft, affected = prepare_fold_texture_chain(
                        index, before, decision.keys[0], batch, hidden_bodies=hidden,
                        replace_existing=decision.replace_existing,
                    )
                    if affected != decision.route:
                        raise ValueError('The reviewed texture route has changed. Review the faces again.')
                elif keep_alignment and batch:
                    draft, affected = prepare_aligned_texture_batch(
                        index, before, decision.keys[0], batch, hidden_bodies=hidden,
                        replace_existing=decision.replace_existing,
                    )
                else:
                    if target is None or self._body_from_face(target) is None:
                        raise ValueError('Choose one visible target face in Appearance to copy or move a texture.')
                    draft = transfer_texture_assignment(index, before, decision.keys[0], target,
                                                        move=decision.action == 'move',
                                                        replace_existing=decision.replace_existing,
                                                        keep_alignment=keep_alignment, across_fold=across_fold, hidden_bodies=hidden)
                    affected = (next(row.face for row in rows if row.key == decision.keys[0]), target)
                if keep_alignment or across_fold or chain_requested:
                    source, *changed_faces = affected
                    refs = (review_texture_map(index, before, (source,), hidden),
                            *(review_texture_map(index, draft, (face,), hidden) for face in changed_faces))
                    if any(review is None for review in refs):
                        raise ValueError('Choose two visible, different faces for aligned texture copying.')
                    targets = {review.face: review for review in self.preview_history.current.texture_edits}
                    targets.update((review.face, review) for review in refs)
                    texture_edits = tuple(targets[face] for face in sorted(targets))
                self.browser.preflight_face_patterns(draft)
        except (ValueError, RuntimeError) as error:
            self._status(str(error))
            return False
        if not self._record_preview(faces=draft, texture_edits=texture_edits):
            return False
        self.image_pattern_editor.hide()
        self.pattern_editor.hide()
        self._refresh_reset()
        self._status('Preview changed. Select Done to keep it.')
        return True

    def open_texture_map_controls(self, review):
        if not self._current_scene() or not self._face_mode or self.targets != {review.face}:
            return False
        try:
            editor = texture_map_editor(self.browser.face_appearance_index(self.bodies), self.faces, review,
                                        self.browser.hidden_bodies)
        except (ValueError, RuntimeError) as error:
            self._status(str(error))
            return False
        if not (self._edit_image_pattern() if editor == 'image' else self._edit_pattern()):
            return False
        self._texture_map_review = review
        control = self.image_pattern_editor if editor == 'image' else self.pattern_editor
        scroll = getattr(self.owner, 'operation_scroll', None)
        if isinstance(scroll, QtWidgets.QScrollArea):
            QtCore.QTimer.singleShot(0, self, lambda: scroll.ensureWidgetVisible(control) if control.isVisible() else None)
        return True

    def _edit_image_pattern(self):
        self._texture_map_review = None
        self.texture_placement.cancel()
        try:
            seed, extent, chart, full_selection, _full_meridian = self._pattern_inputs()
            self.image_pattern_editor.restart(seed, self.targets, extent, chart=chart, full_selection=full_selection)
        except (ValueError, RuntimeError) as error:
            self._status(str(error))
            return False
        self.pattern_editor.hide()
        self.image_pattern_editor.show()
        return True

    def _apply_image_pattern(self, pattern):
        self.texture_placement.cancel()
        if self.image_pattern_editor.review_targets != self.targets:
            self.image_pattern_editor.set_error('The selected faces changed. Reopen Image Texture.')
            return False
        if not self._preview_pattern(pattern, texture_review=self._texture_map_review):
            self.image_pattern_editor.set_error(self.message.text())
            return False
        self._texture_map_review = None
        self.image_pattern_editor.hide()
        return True

    def _edit_pattern(self):
        self._texture_map_review = None
        self.texture_placement.cancel()
        try:
            seed, extent, chart, full_selection, full_meridian = self._pattern_inputs()
            self.pattern_editor.restart(seed, self.targets, extent, chart=chart, full_selection=full_selection,
                                        full_meridian=full_meridian)
        except (ValueError, RuntimeError) as error:
            self._status(str(error))
            return False
        self.image_pattern_editor.hide()
        self.pattern_editor.show()
        return True

    def _apply_procedural_pattern(self, pattern):
        self.texture_placement.cancel()
        if self.pattern_editor.review_targets != self.targets:
            self.pattern_editor.set_error('The selected faces changed. Reopen Face Pattern.')
            return False
        if not self._preview_pattern(pattern, texture_review=self._texture_map_review):
            self.pattern_editor.set_error(self.message.text())
            return False
        self._texture_map_review = None
        self.pattern_editor.hide()
        return True

    def _change_scope(self, index):
        self.texture_placement.cancel()
        if self._face_mode:
            self.face_targets = self.targets
        elif self._component_mode:
            self.component_targets = self.targets
        else:
            self._body_targets = self.targets
        self._face_mode = index == 1
        self._component_mode = index == 2
        self.targets = (self.component_targets if self._component_mode else
                        self.face_targets if self._face_mode else self._body_targets)
        self._status('')
        self._sync_targets(sync_tree=True)

    def _save_custom_swatch(self):
        selected = self._asset(self.selected_swatch)
        self._new_asset(self.selected_color, self.selected_color.upper(),
                        finish=selected.get('finish') if selected else self.selected_finish)

    def _asset(self, identity):
        if identity is None:
            return None
        index = swatch_index(self.palette, identity)
        return self.palette[index] if index is not None else None

    def _new_asset(self, color, name, *, duplicate=False, finish=None):
        suffix = self.translate(' copy') if duplicate else ''
        name = unique_swatch_name(self.palette, name, suffix=suffix)
        return self._edit_asset(new_swatch_id(), color, name, create=True, finish=finish)

    def _edit_asset(self, identity, color, name, *, create=False, finish=None):
        if not self._current_scene():
            return False
        dialog = AppearanceSwatchDialog(self.palette, color, name, asset=identity, create=create, finish=finish, parent=self)
        try:
            if dialog.exec() != QtWidgets.QDialog.Accepted or dialog.edited is None or not self._current_scene():
                return False
            bodies, faces = self.draft, self.faces
            if not create:
                finish = dialog.edited[swatch_index(dialog.edited, identity)].get('finish')
                bodies = update_appearance_asset_links(bodies, identity, dialog.new_color, finish=finish)
                faces = update_appearance_asset_links(faces, identity, dialog.new_color, finish=finish)
            if (bodies, faces, dialog.edited) != (self.draft, self.faces, self.palette):
                if not self._record_preview(bodies=bodies, faces=faces, palette=dialog.edited):
                    return False
            self._choose_color_source(dialog.new_color, identity=identity)
            self._update_design()
            self._status('Color saved in this design. Select Done to keep it.')
            return True
        finally:
            dialog.deleteLater()

    def _remove_asset(self, identity):
        if not self._record_preview(palette=remove_appearance_asset(self.palette, identity),
                                    bodies=update_appearance_asset_links(self.draft, identity, None),
                                    faces=update_appearance_asset_links(self.faces, identity, None)):
            return False
        if self.selected_swatch == identity:
            self._choose_color_source(self.selected_color)
        self._update_design()
        self._status('Saved color removed from the palette. Model appearance stays unchanged.')

    def _edit_swatch(self, color, name, *, replaces=None):
        dialog = AppearanceSwatchDialog(self.palette, color, name, replaces=replaces, parent=self,
                                        used=any(item.get('color') == replaces for item in (*self.draft, *self.faces)))
        try:
            if dialog.exec() != QtWidgets.QDialog.Accepted or dialog.edited is None or not self._current_scene():
                return False
            bodies, faces = self.draft, self.faces
            if (dialog.update_bodies.isEnabled() and dialog.update_bodies.isChecked()
                    and replaces is not None and dialog.new_color != replaces):
                bodies = replace_applied_color(bodies, replaces, dialog.new_color)
                faces = replace_face_appearance_color(faces, replaces, dialog.new_color)
            if (bodies, faces, dialog.edited) != (self.draft, self.faces, self.palette):
                if not self._record_preview(bodies=bodies, faces=faces, palette=dialog.edited):
                    return False
            self.color.setText(dialog.new_color.upper())
            self._update_design()
            self._status('Color saved in this design. Select Done to keep it.')
            return True
        finally:
            dialog.deleteLater()

    def _remove_swatch(self, color):
        if not self._record_preview(palette=remove_appearance_swatch(self.palette, color)):
            return False
        self._update_design()
        self._status('Saved color removed from the palette. Model appearance stays unchanged.')

    def _manage_favorite(self, name, color, *, remove=False, finish=None):
        try:
            self.favorites.update(name, color, remove=remove, finish=finish)
        except ValueError as exc:
            self._status(str(exc))
            return False
        if self.library_source.currentIndex() == 1:
            self._populate_library()
        self._status('Removed from Favorites.' if remove else 'A copy was saved to Favorites on this computer.')
        return True

    def _show_swatch_menu(self, position, *, library=False):
        source = self.library if library else self.in_design
        if (item := source.itemAt(position)) is None:
            return
        color, label, kind = item.data(COLOR_ROLE), item.text(), item.data(PRESET_ROLE)
        identity = item.data(ASSET_ROLE)
        finish = item.data(FINISH_ROLE)
        menu = QtWidgets.QMenu(source)
        apply = menu.addAction('Apply to Selection', lambda: self._apply_swatch(item))
        apply.setEnabled(bool(self.targets))
        if kind != 'default':
            menu.addSeparator()
            if kind == 'asset':
                menu.addAction('Edit Saved Color…', lambda: self._edit_asset(identity, color, label))
                menu.addAction('Duplicate Appearance…', lambda: self._new_asset(color, label, duplicate=True, finish=finish))
                menu.addAction('Remove Saved Color', lambda: self._remove_asset(identity))
            elif kind == 'saved':
                menu.addAction('Edit Saved Color…', lambda: self._edit_swatch(color, label, replaces=color))
                menu.addAction('Duplicate Appearance…', lambda: self._new_asset(color, label, duplicate=True, finish=finish))
                menu.addAction('Remove Saved Color', lambda: self._remove_swatch(color))
            else:
                menu.addAction('Save Color to Design…', lambda: self._new_asset(color, label, finish=finish))
            if self.favorites.available:
                favorite_name = item.data(BUILTIN_NAME_ROLE) or label
                key = favorite_key(favorite_name, color, finish)
                favored = any(favorite_key(entry['name'], entry['color'], entry.get('finish')) == key for entry in self.favorites.load())
                menu.addSeparator()
                menu.addAction('Remove from Favorites' if favored else 'Copy to Favorites',
                               lambda: self._manage_favorite(favorite_name, color, remove=favored, finish=finish))
        try:
            menu.exec(source.viewport().mapToGlobal(position))
        finally:
            menu.deleteLater()

    def _choose_color_source(self, color, *, identity=None, default=False, finish=None):
        with QtCore.QSignalBlocker(self.color):
            self.color.setText(color.upper())
        self.selected_swatch = identity
        self.selected_finish = finish
        self.selected_default = default
        self._update_color_controls()

    def _choose_swatch(self, item):
        self._choose_color_source(item.data(COLOR_ROLE), identity=item.data(ASSET_ROLE),
                                  default=item.data(PRESET_ROLE) == 'default', finish=item.data(FINISH_ROLE))

    def _apply_swatch(self, item):
        self._choose_swatch(item)
        return self.apply_color()

    def _choose_custom_color(self):
        color = QtWidgets.QColorDialog.getColor(QtGui.QColor(self.selected_color), self, 'Custom Appearance')
        if color.isValid():
            self._choose_color_source(color.name())

    def _input_color_changed(self):
        self.selected_swatch = None
        self.selected_finish = None
        self.selected_default = False
        self._update_color_controls()

    def _update_color_controls(self):
        try:
            self.selected_color = validate_appearance_color(self.color.text())
            valid = True
        except ValueError:
            valid = False
        source = self._asset(self.selected_swatch)
        message = (self.translate('Linked swatch: {name}').format(name=source['name']) if source
                   else self.translate('Inherited color') if self.selected_default else '')
        self.color_source.setText(message)
        self.color_source.setVisible(bool(message))
        self.color_button.setIcon(swatch_icon(self.selected_color))
        self.apply_button.setEnabled(valid and bool(self._body_targets_for_scope()))
        self.save_color_button.setEnabled(valid)

    def _sync_targets(self, *, sync_tree=False):
        selected = sorted(self.targets)
        if self._face_mode:
            labels = [self.translate('Face {number}').format(number=index + 1) for index in selected]
            hint = 'Select faces on the model, or drag a swatch onto a face. Ctrl-click toggles a face.'
        elif self._component_mode:
            rows = self.browser.object_rows
            labels = [rows['component', identity].text(0) for identity in selected
                      if ('component', identity) in rows]
            hint = 'Select a component row, or drag a swatch onto one of its visible bodies.'
        else:
            labels = [self.browser.object_rows[('body', index)].text(0) if ('body', index) in self.browser.object_rows
                      else f'Body {index + 1}' for index in selected]
            hint = 'Select bodies in the canvas or Browser. Ctrl-click to add or remove a body, or drag a swatch onto a body.'
        self.hint.setText(self.translate(hint))
        self.clear_faces.setVisible(not self._face_mode)
        scope = 'components' if self._component_mode else 'faces' if self._face_mode else 'bodies'
        self.apply_button.setAccessibleName(f'Apply appearance to selected {scope}')
        self.reset_button.setToolTip(self.translate(
            'Restore the body color on selected faces' if self._face_mode
            else 'Remove appearance overrides from selected bodies'))
        self.targets_label.setText('None' if not labels else ', '.join(labels[:2]) +
                                   (f' +{len(labels) - 2}' if len(labels) > 2 else ''))
        self.targets_label.setToolTip('\n'.join(labels))
        self._update_color_controls()
        self._refresh_reset()
        if sync_tree:
            if self._component_mode:
                self.browser.show_inspection_targets('component', self.targets)
            else:
                self.browser.show_body_targets(() if self._face_mode else self.targets)
            self._sync_face_outline()

    def _clear_face_outline(self):
        if self.face_outline is not None:
            self.manager.highlight_renderer.RemoveActor(self.face_outline)
            self.face_outline = None

    def _outline_faces(self, targets, color, width):
        if not targets or self.manager.plotter.actors.get('main_part') is None:
            return None
        edges = sorted({edge for face in targets for edge in self.manager._body_face_geometry(face)[0]})
        if not edges:
            return None
        outline = pv.merge([self.manager._edge_mesh(edge) for edge in edges], merge_points=False)
        return self.manager._highlight_geometry(outline, color, width=width)

    def _sync_face_outline(self):
        self._clear_face_outline()
        if not self._current_scene():
            return
        targets = {face for face in self.targets if self._body_from_face(face) is not None} if self._face_mode else ()
        if self._component_mode:
            targets = self._faces_for_component_bodies(self._body_targets_for_scope())
        self.face_outline = self._outline_faces(targets, self.manager.selection_color, 2.)
        self.manager.plotter.render()

    def _faces_for_component_bodies(self, bodies):
        return {face for body in bodies for face in self.manager.solid_body_face_ids(body)}

    def _show_drop_faces(self, faces=(), *, render=True):
        targets = frozenset(faces)
        if targets == self.drop_outline_faces:
            return
        if self.drop_outline is not None:
            self.manager.highlight_renderer.RemoveActor(self.drop_outline)
        self.drop_outline_faces = targets
        self.drop_outline = self._outline_faces(targets, '#f1b85a', 3.)
        if render:
            self.manager.plotter.render()

    def _status(self, message):
        self.message.setText(self.translate(message))
        self.message.setVisible(bool(message))

    def _current_scene(self):
        return (self.manager.current_part is self.part and self.manager.parametric_graph is self.graph
                and getattr(self.documents, 'current', None) is self.document
                and getattr(self.manager, 'active_component_occurrence', None) == self.active_occurrence)

    def _paint(self, targets, color, *, identity=None, finish=None):
        if not self._current_scene():
            self._status('The model changed. Reopen Appearance to refresh the selection.')
            return False
        if identity is not None:
            asset = self._asset(identity)
            if asset is None:
                self._status('That appearance swatch no longer exists.')
                return False
            color = asset['color']
            finish = asset.get('finish')
        if self._face_mode:
            if any(self._body_from_face(face) is None for face in targets):
                self._status('Select visible faces in the current view.')
                return False
            try:
                faces = self.browser.face_appearance_index(self.bodies).edit(self.faces, targets, color, swatch=identity, finish=finish)
            except ValueError as exc:
                self._status(str(exc))
                return False
            if faces == self.faces:
                self._status('The selected faces already have this appearance.')
                return True
            if not self._record_preview(faces=faces):
                return False
            self._update_design()
            self._status('Face color preview. Select Done to keep it.')
            return True
        groups = None
        if self._component_mode:
            witnesses = self._component_witnesses(targets)
            if not witnesses:
                self._status('Show all bodies of each reviewed component before applying Appearance.')
                return False
            groups = tuple(sorted(({**dict(self.preview_history.current.groups), **dict(witnesses)}).items()))
            targets = self._component_bodies(witnesses)
        try:
            draft = edit_body_appearances(self.draft, self.bodies, self.names, targets, color, swatch=identity, finish=finish)
        except ValueError as exc:
            self._status(str(exc))
            return False
        faces = (clear_body_face_appearances(self.faces, self.names, targets)
                 if self.clear_faces.isChecked() else self.faces)
        if draft == self.draft and faces == self.faces:
            self._status('The selected bodies already have this appearance.')
            return True
        if not self._record_preview(bodies=draft, faces=faces, groups=groups):
            return False
        self._update_design()
        count = len(targets)
        self._status(f'Preview on {count} {"body" if count == 1 else "bodies"}. Select Done to keep it.')
        return True

    def apply_color(self):
        return self._paint(self.targets, None if self.selected_default else self.color.text(),
                           identity=self.selected_swatch, finish=self.selected_finish)

    def _select_canvas_target(self, target, modifiers):
        if target is None:
            return
        if modifiers & (QtCore.Qt.ControlModifier | QtCore.Qt.ShiftModifier):
            self.targets.symmetric_difference_update({target})
        else:
            self.targets = {target}
        self._sync_targets(sync_tree=True)

    def _browser_selection(self, keys):
        if self._face_mode:
            self.browser.show_body_targets(())
            return
        if self._component_mode:
            self.targets = {identity for kind, identity in keys if kind == 'component'}
            self._sync_targets()
            self._sync_face_outline()
            return
        self.targets = {index for kind, index in keys if kind == 'body' and 0 <= index < len(self.bodies)}
        self._sync_targets()

    def _body_from_face(self, face):
        if not 0 <= face < len(self.face_owners):
            return None
        owner = int(self.face_owners[face])
        return owner if owner >= 0 and owner not in self.browser.hidden_bodies else None

    def _target_from_face(self, face):
        owner = self._body_from_face(face)
        if self._component_mode:
            match = visible_appearance_at_body(self.graph, owner, self.browser.hidden_bodies)
            return match[0] if match is not None and self.active_occurrence in (None, match[0]) else None
        return (int(face) if self._face_mode else owner) if owner is not None else None

    def cancel_geometry_pick(self):
        return self.texture_placement.cancel()

    def scene_click(self):
        if self.texture_placement.accept_click():
            return True
        if self._current_scene():
            self._select_canvas_target(self._target_from_face(self.manager._get_face_under_mouse()[0]),
                                       QtWidgets.QApplication.keyboardModifiers())

    def _drop_target(self, surface, point):
        if surface is self.browser.viewport():
            if self._face_mode:
                return None
            item = self.browser.itemAt(point)
            key = item.data(0, self.browser.OBJECT_ROLE) if item else None
            scope = 'component' if self._component_mode else 'body'
            return key[1] if key and key[0] == scope else None
        x, y = self.owner.scene_selection._display_point(point)
        interactor = self.manager.plotter.iren.interactor
        previous = interactor.GetEventPosition()
        interactor.SetEventPosition(round(x), round(y))
        try:
            return self._target_from_face(self.manager._get_face_under_mouse()[0])
        finally:
            interactor.SetEventPosition(*previous)

    def _drop_color(self, event):
        mime = event.mimeData()
        if not mime.hasFormat(COLOR_MIME) or event.source() not in (self.library, self.in_design):
            return None
        value = bytes(mime.data(COLOR_MIME))
        if value == DEFAULT_SWATCH:
            return None, None
        try:
            if value.startswith(ASSET_PREFIX):
                if event.source() is not self.in_design or len(value) != len(ASSET_PREFIX) + 32:
                    return None
                identity = validate_swatch_id(value[len(ASSET_PREFIX):].decode('ascii'))
                asset = self._asset(identity)
                return (asset['color'], identity) if asset is not None else None
            if value.startswith(FINISH_PREFIX):
                if event.source() is not self.library or len(value) > 24:
                    return None
                raw_color, *values = value[len(FINISH_PREFIX):].decode('ascii').split(':')
                color = validate_appearance_color(raw_color)
                key = tuple(map(int, values))
                if len(key) != 2 or not all(0 <= percent <= 100 for percent in key):
                    return None
                if not any(entry['color'] == color and 'finish' in entry and finish_key(entry['finish']) == key
                           for entry in self.favorites.load()):
                    return None
                return color, None, dict(zip(FINISH_KEYS, key))
            return validate_appearance_color(value.decode('ascii')), None
        except (ValueError, UnicodeDecodeError):
            return None

    def eventFilter(self, watched, event):
        kind = event.type()
        if watched not in self.drop_surfaces:
            return super().eventFilter(watched, event)
        if kind == QtCore.QEvent.DragLeave:
            self._show_drop_faces()
            return super().eventFilter(watched, event)
        if kind not in (QtCore.QEvent.DragEnter, QtCore.QEvent.DragMove, QtCore.QEvent.Drop):
            return super().eventFilter(watched, event)
        color = self._drop_color(event)
        if color is None or not self._current_scene():
            self._show_drop_faces()
            return super().eventFilter(watched, event)
        if kind != QtCore.QEvent.DragEnter:
            target = self._drop_target(watched, event.position().toPoint())
            if target is None:
                self._show_drop_faces()
                event.ignore()
                return True
            targets = set(self.targets) if target in self.targets else {target}
            if self._face_mode:
                # A Browser visibility change can outlive this panel's
                # multiselection. Hover and drop must agree on visible faces.
                targets = {face for face in targets if self._body_from_face(face) is not None}
                if not targets:
                    self._show_drop_faces()
                    event.ignore()
                    return True
            faces = targets if self._face_mode else ()
            if self._component_mode:
                witnesses = self._component_witnesses(targets)
                if not witnesses:
                    self._show_drop_faces()
                    event.ignore()
                    return True
                faces = self._faces_for_component_bodies(self._component_bodies(witnesses))
            if kind == QtCore.QEvent.DragMove:
                self._show_drop_faces(faces)
            elif kind == QtCore.QEvent.Drop:
                self._show_drop_faces(render=False)
                if not self._paint(targets, color[0], identity=color[1], finish=color[2] if len(color) > 2 else None):
                    self.manager.plotter.render()
                    event.ignore()
                    return True
                self.targets = targets
                self._sync_targets(sync_tree=True)
        event.setDropAction(QtCore.Qt.CopyAction)
        event.accept()
        return True

    def _appearance_visibility_changed(self):
        if self._component_mode:
            self._show_drop_faces(render=False)
            self._sync_targets()
            self._sync_face_outline()

    def activate(self):
        # Do not let the opaque selection fill cover the color preview. Keep
        # the original selection intact, including native face/edge/vertex IDs.
        self.manager.clear_scene_hover(render=False)
        actors = [self.manager.highlight_actor, *self.manager.project_selection.outlines.values(),
                  *self.manager.edge_selection_actors, *self.manager.selected_vertices.values()]
        for actor in actors:
            if actor is not None:
                self.previous_highlights.append((actor, actor.GetVisibility()))
                actor.SetVisibility(False)
        self.browser.prefer_appearance_preview(True)
        self.browser.body_target_picker = self._browser_selection
        self.browser.body_visibility_changed.connect(self._appearance_visibility_changed)
        self.visibility_connected = True
        self._sync_targets(sync_tree=True)
        for widget in (self.owner.plotter, self.browser.viewport()):
            self.drop_surfaces[widget] = widget.acceptDrops()
            widget.setAcceptDrops(True)
            widget.installEventFilter(self)
        self.manager.plotter.render()

    def accept(self):
        if self._frame_targets_current(self.preview_history.current):
            super().accept()
        elif not self._current_scene():
            self._status('The model changed. Reopen Appearance to refresh the selection.')

    def finish_preview(self, result):
        self.texture_placement.cancel()
        self._show_drop_faces(render=False)
        self._clear_face_outline()
        self.browser.body_target_picker = None
        if self.visibility_connected:
            self.browser.body_visibility_changed.disconnect(self._appearance_visibility_changed)
            self.visibility_connected = False
        for widget, previous in self.drop_surfaces.items():
            widget.removeEventFilter(self)
            widget.setAcceptDrops(previous)
        self.drop_surfaces.clear()
        for actor, visible in self.previous_highlights:
            actor.SetVisibility(visible)
        self.previous_highlights.clear()
        self.browser.sync_scene_selection()
        self.browser.prefer_appearance_preview(False)
        if result == QtWidgets.QDialog.Accepted and self._frame_targets_current(self.preview_history.current):
            self.browser.finish_appearance_preview(
                bodies=self.draft if self.draft != self.original else None,
                faces=self.faces if self.faces != self.original_faces else None,
                palette=self.palette if self.palette != self.original_palette else None)
        else:
            self.browser.finish_appearance_preview()
