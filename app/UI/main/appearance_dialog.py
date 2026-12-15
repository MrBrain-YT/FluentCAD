"""The Design workspace Appearance panel and its transient body-paint session."""
from PySide6 import QtCore, QtGui, QtWidgets
import pyvista as pv

from UI.main.appearance_swatch_dialog import AppearanceSwatchDialog
from UI.model.appearance_palette import remove_appearance_swatch, replace_applied_color
from UI.model.face_appearance import clear_body_face_appearances, replace_face_appearance_color
from UI.model.body_appearance import (
    DEFAULT_BODY_COLOR, edit_body_appearances, resolve_body_appearances, validate_appearance_color,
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
COLOR_MIME = 'application/x-fluentcad-appearance-rgb'
DEFAULT_SWATCH = b'default'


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
        mime.setData(COLOR_MIME, DEFAULT_SWATCH if item.data(PRESET_ROLE) == 'default' else color.encode('ascii'))
        drag = QtGui.QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(swatch_icon(color, size=30).pixmap(30, 30))
        drag.setHotSpot(QtCore.QPoint(15, 15))
        drag.exec(QtCore.Qt.CopyAction)


class AppearanceDialog(QtWidgets.QDialog):
    kind = 'appearance'
    result_shape = None

    def __init__(self, owner, initial=(), *, initial_faces=()):
        super().__init__(owner.window)
        self.owner = owner
        self.manager = owner.action_manager
        self.browser = owner.model_browser
        self.part = self.manager.current_part
        self.graph = self.manager.parametric_graph
        self.bodies = list(self.part.solids())
        self.names = self.browser._current_body_ids()
        self.face_owners = self.browser.body_topology(self.bodies).owners
        self.original = self.browser.body_appearance_snapshot()
        self.draft = self.browser.body_appearance_snapshot()
        self.original_faces = self.browser.face_appearance_snapshot()
        self.faces = self.browser.face_appearance_snapshot()
        self.face_targets = {index for index in initial_faces if self._body_from_face(index) is not None}
        self._body_targets = set()
        self._face_mode = bool(self.face_targets)
        self.translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
        self.original_palette = self.browser.appearance_palette_snapshot()
        self.palette = self.browser.appearance_palette_snapshot()
        self.targets = set(index for index in initial if 0 <= index < len(self.bodies))
        self._body_targets = self.targets
        if self._face_mode:
            self.targets = self.face_targets
        self.drop_surfaces = {}
        self.previous_highlights = []
        self.face_outline = None
        self.selected_color = DEFAULT_BODY_COLOR
        self.setWindowTitle('Appearance')
        self._build_ui()
        self._populate_library()
        self._update_design()
        self._sync_targets()

    def _build_ui(self):
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(2, 4, 2, 4)
        layout.setSpacing(5)
        form = QtWidgets.QFormLayout()
        self.scope = QtWidgets.QComboBox()
        self.scope.addItems(tuple(map(self.translate, ('Bodies', 'Faces'))))
        self.scope.setCurrentIndex(int(self._face_mode))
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
        self.color.textChanged.connect(self._update_color_controls)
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
        self.clear_faces = QtWidgets.QCheckBox('Also clear individual face colors')
        self.clear_faces.setToolTip(self.translate('Paint the whole body without keeping individual face colors.'))
        self.clear_faces.toggled.connect(self._refresh_reset)
        layout.addWidget(self.clear_faces)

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
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText('Search colors')
        self.search.setAccessibleName('Search appearance library')
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter_library)
        library_heading.addWidget(self.search, 1)
        layout.addLayout(library_heading)
        self.library = SwatchList('Appearance library', self)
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
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setText('Done')
        for button in self.findChildren(QtWidgets.QPushButton):
            button.setAutoDefault(False)
        layout.addWidget(self.buttons)

    def _populate_library(self):
        for section, label, color in PALETTE:
            item = self.library.add_swatch(label, color, section)
            item.setData(COLOR_ROLE + 1, section)

    def _filter_library(self, value):
        terms = value.casefold().split()
        visible = 0
        for index in range(self.library.count()):
            item = self.library.item(index)
            matches = all(word in item.toolTip().casefold() for word in terms)
            item.setHidden(not matches)
            visible += matches
        self.empty_library.setVisible(not visible)

    def _update_design(self):
        self.in_design.clear()
        counts = {}
        resolved = resolve_body_appearances(self.draft, self.bodies, self.names)
        for mode, colors in enumerate((resolved, self._resolved_faces())):
            for color in colors.values():
                counts.setdefault(color, [0, 0])[mode] += 1
        default = self.in_design.add_swatch('Default', DEFAULT_BODY_COLOR, 'Model default')
        default.setData(PRESET_ROLE, 'default')
        labels = {color: name for _, name, color in PALETTE}
        for entry in self.palette:
            color = entry['color']
            body_count, face_count = counts.pop(color, (0, 0))
            item = self.in_design.add_swatch(entry['name'], color, self._usage_label(body_count, face_count))
            item.setData(PRESET_ROLE, 'saved')
        for color, (body_count, face_count) in sorted(counts.items()):
            self.in_design.add_swatch(labels.get(color, color.upper()), color, self._usage_label(body_count, face_count))
        self.in_design.setFixedHeight(max(30, min(74, 6 + self.in_design.count() * 23)))
        self._refresh_reset()

    def _resolved_faces(self):
        return self.browser.face_appearance_index(self.bodies).resolve(self.faces) if self.faces else {}

    def _usage_label(self, bodies, faces):
        if faces:
            detail = self.translate('Faces: {count}').format(count=faces)
            if bodies:
                detail = self.translate('Bodies: {count}').format(count=bodies) + ' · ' + detail
            return detail
        return self.translate('1 body' if bodies == 1 else '{count} bodies').format(count=bodies)

    def _refresh_reset(self):
        colors = self._resolved_faces() if self._face_mode else resolve_body_appearances(self.draft, self.bodies, self.names)
        clear_faces = (not self._face_mode and self.clear_faces.isChecked()
                       and self.faces != clear_body_face_appearances(self.faces, self.names, self.targets))
        self.reset_button.setEnabled(clear_faces or any(index in colors for index in self.targets))

    def _change_scope(self, index):
        if self._face_mode:
            self.face_targets = self.targets
        else:
            self._body_targets = self.targets
        self._face_mode = index == 1
        self.targets = self.face_targets if self._face_mode else self._body_targets
        self._status('')
        self._sync_targets(sync_tree=True)

    def _save_custom_swatch(self):
        existing = next((entry for entry in self.palette if entry['color'] == self.selected_color), None)
        self._edit_swatch(self.selected_color, existing['name'] if existing else self.selected_color.upper(),
                          replaces=self.selected_color if existing else None)

    def _edit_swatch(self, color, name, *, replaces=None):
        dialog = AppearanceSwatchDialog(self.palette, color, name, replaces=replaces, parent=self,
                                        used=any(item.get('color') == replaces for item in (*self.draft, *self.faces)))
        try:
            if dialog.exec() != QtWidgets.QDialog.Accepted or dialog.edited is None:
                return False
            if (dialog.update_bodies.isEnabled() and dialog.update_bodies.isChecked()
                    and replaces is not None and dialog.new_color != replaces):
                self.draft = replace_applied_color(self.draft, replaces, dialog.new_color)
                self.faces = replace_face_appearance_color(self.faces, replaces, dialog.new_color)
                self.browser.preview_appearance(bodies=self.draft, faces=self.faces)
            self.palette = dialog.edited
            self.color.setText(dialog.new_color.upper())
            self._update_design()
            self._status('Color saved in this design. Select Done to keep it.')
            return True
        finally:
            dialog.deleteLater()

    def _remove_swatch(self, color):
        self.palette = remove_appearance_swatch(self.palette, color)
        self._update_design()
        self._status('Saved color removed from the palette. Model appearance stays unchanged.')

    def _show_swatch_menu(self, position):
        if (item := self.in_design.itemAt(position)) is None:
            return
        color, label, kind = item.data(COLOR_ROLE), item.text(), item.data(PRESET_ROLE)
        menu = QtWidgets.QMenu(self.in_design)
        apply = menu.addAction('Apply to Selection', lambda: self._paint(self.targets, None if kind == 'default' else color))
        apply.setEnabled(bool(self.targets))
        if kind != 'default':
            menu.addSeparator()
            if kind == 'saved':
                menu.addAction('Edit Saved Color…', lambda: self._edit_swatch(color, label, replaces=color))
                menu.addAction('Remove Saved Color', lambda: self._remove_swatch(color))
            else:
                menu.addAction('Save Color to Design…', lambda: self._edit_swatch(color, label))
        try:
            menu.exec(self.in_design.viewport().mapToGlobal(position))
        finally:
            menu.deleteLater()

    def _choose_swatch(self, item):
        self.color.setText(item.data(COLOR_ROLE).upper())

    def _apply_swatch(self, item):
        self._choose_swatch(item)
        self._paint(self.targets, None if item.data(PRESET_ROLE) == 'default' else item.data(COLOR_ROLE))

    def _choose_custom_color(self):
        color = QtWidgets.QColorDialog.getColor(QtGui.QColor(self.selected_color), self, 'Custom Appearance')
        if color.isValid():
            self.color.setText(color.name().upper())

    def _update_color_controls(self):
        try:
            self.selected_color = validate_appearance_color(self.color.text())
            valid = True
        except ValueError:
            valid = False
        self.color_button.setIcon(swatch_icon(self.selected_color))
        self.apply_button.setEnabled(valid and bool(self.targets))
        self.save_color_button.setEnabled(valid)

    def _sync_targets(self, *, sync_tree=False):
        selected = sorted(self.targets)
        if self._face_mode:
            labels = [self.translate('Face {number}').format(number=index + 1) for index in selected]
            hint = 'Select faces on the model, or drag a swatch onto a face. Ctrl-click toggles a face.'
        else:
            labels = [self.browser.object_rows[('body', index)].text(0) if ('body', index) in self.browser.object_rows
                      else f'Body {index + 1}' for index in selected]
            hint = 'Select bodies in the canvas or Browser. Ctrl-click to add or remove a body, or drag a swatch onto a body.'
        self.hint.setText(self.translate(hint))
        self.clear_faces.setVisible(not self._face_mode)
        scope = 'faces' if self._face_mode else 'bodies'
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
            self.browser.show_body_targets(() if self._face_mode else self.targets)
            self._sync_face_outline()

    def _clear_face_outline(self):
        if self.face_outline is not None:
            self.manager.highlight_renderer.RemoveActor(self.face_outline)
            self.face_outline = None

    def _sync_face_outline(self):
        self._clear_face_outline()
        if not self._current_scene():
            return
        targets = {face for face in self.targets if self._body_from_face(face) is not None} if self._face_mode else ()
        if targets and self.manager.plotter.actors.get('main_part') is not None:
            edges = sorted({edge for face in targets for edge in self.manager._body_face_geometry(face)[0]})
            if edges:
                outline = pv.merge([self.manager._edge_mesh(edge) for edge in edges], merge_points=False)
                self.face_outline = self.manager._highlight_geometry(outline, self.manager.selection_color, width=2.)
        self.manager.plotter.render()

    def _status(self, message):
        self.message.setText(self.translate(message))
        self.message.setVisible(bool(message))

    def _current_scene(self):
        return self.manager.current_part is self.part and self.manager.parametric_graph is self.graph

    def _paint(self, targets, color):
        if not self._current_scene():
            self._status('The model changed. Reopen Appearance to refresh the selection.')
            return False
        if self._face_mode:
            if any(self._body_from_face(face) is None for face in targets):
                self._status('Select visible faces in the current view.')
                return False
            try:
                faces = self.browser.face_appearance_index(self.bodies).edit(self.faces, targets, color)
            except ValueError as exc:
                self._status(str(exc))
                return False
            if faces == self.faces:
                self._status('The selected faces already have this appearance.')
                return True
            self.faces = faces
            self.browser.preview_face_appearances(faces)
            self._update_design()
            self._status('Face color preview. Select Done to keep it.')
            return True
        try:
            draft = edit_body_appearances(self.draft, self.bodies, self.names, targets, color)
        except ValueError as exc:
            self._status(str(exc))
            return False
        faces = (clear_body_face_appearances(self.faces, self.names, targets)
                 if self.clear_faces.isChecked() else self.faces)
        if draft == self.draft and faces == self.faces:
            self._status('The selected bodies already have this appearance.')
            return True
        self.browser.preview_appearance(bodies=draft, faces=faces)
        self.draft, self.faces = draft, faces
        self._update_design()
        count = len(targets)
        self._status(f'Preview on {count} {"body" if count == 1 else "bodies"}. Select Done to keep it.')
        return True

    def apply_color(self):
        return self._paint(self.targets, self.color.text())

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
        self.targets = {index for kind, index in keys if kind == 'body' and 0 <= index < len(self.bodies)}
        self._sync_targets()

    def _body_from_face(self, face):
        if not 0 <= face < len(self.face_owners):
            return None
        owner = int(self.face_owners[face])
        return owner if owner >= 0 and owner not in self.browser.hidden_bodies else None

    def _target_from_face(self, face):
        owner = self._body_from_face(face)
        return (int(face) if self._face_mode else owner) if owner is not None else None

    def scene_click(self):
        if self._current_scene():
            self._select_canvas_target(self._target_from_face(self.manager._get_face_under_mouse()[0]),
                                       QtWidgets.QApplication.keyboardModifiers())

    def _drop_target(self, surface, point):
        if surface is self.browser.viewport():
            if self._face_mode:
                return None
            item = self.browser.itemAt(point)
            key = item.data(0, self.browser.OBJECT_ROLE) if item else None
            return key[1] if key and key[0] == 'body' else None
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
            return DEFAULT_SWATCH
        try:
            return validate_appearance_color(value.decode('ascii'))
        except (ValueError, UnicodeDecodeError):
            return None

    def eventFilter(self, watched, event):
        if watched not in self.drop_surfaces or event.type() not in (
                QtCore.QEvent.DragEnter, QtCore.QEvent.DragMove, QtCore.QEvent.Drop):
            return super().eventFilter(watched, event)
        color = self._drop_color(event)
        if color is None or not self._current_scene():
            return super().eventFilter(watched, event)
        if event.type() != QtCore.QEvent.DragEnter:
            target = self._drop_target(watched, event.position().toPoint())
            if target is None:
                event.ignore()
                return True
            if event.type() == QtCore.QEvent.Drop:
                targets = self.targets if target in self.targets else {target}
                if not self._paint(targets, None if color == DEFAULT_SWATCH else color):
                    event.ignore()
                    return True
                self.targets = targets
                self._sync_targets(sync_tree=True)
        event.setDropAction(QtCore.Qt.CopyAction)
        event.accept()
        return True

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
        self.browser.body_target_picker = self._browser_selection
        self._sync_targets(sync_tree=True)
        for widget in (self.owner.plotter, self.browser.viewport()):
            self.drop_surfaces[widget] = widget.acceptDrops()
            widget.setAcceptDrops(True)
            widget.installEventFilter(self)
        self.manager.plotter.render()

    def finish_preview(self, result):
        self._clear_face_outline()
        self.browser.body_target_picker = None
        for widget, previous in self.drop_surfaces.items():
            widget.removeEventFilter(self)
            widget.setAcceptDrops(previous)
        self.drop_surfaces.clear()
        for actor, visible in self.previous_highlights:
            actor.SetVisibility(visible)
        self.previous_highlights.clear()
        self.browser.sync_scene_selection()
        if result == QtWidgets.QDialog.Accepted and self._current_scene():
            self.browser.finish_appearance_preview(
                bodies=self.draft if self.draft != self.original else None,
                faces=self.faces if self.faces != self.original_faces else None,
                palette=self.palette if self.palette != self.original_palette else None)
        else:
            self.browser.finish_appearance_preview()
