"""Document-specific camera, bookmarks and display controls."""
import pyvista as pv
from PySide6 import QtCore, QtWidgets
from copy import deepcopy

from UI.main.workspace_controls import chrome_button
from UI.model.document_view import validate_document_view


DISPLAY_LABELS = {'shaded': 'Shaded', 'edges': 'Shaded with edges',
                  'wireframe': 'Wireframe', 'hidden': 'Hidden line removal', 'xray': 'Transparent'}


class ViewControls:
    def __init__(self, owner):
        self.owner = owner
        self.named = {}
        self.display = 'shaded'
        self.grid = False
        self.menu = owner.view_menu
        self.style_menu = self.menu.addMenu('Visual style')
        self.style_actions = {}
        for key, title in DISPLAY_LABELS.items():
            action = self.style_menu.addAction(title)
            action.setCheckable(True)
            action.triggered.connect(lambda _checked=False, key=key: self.set_display(key))
            self.style_actions[key] = action
        self.grid_action = self.menu.addAction('Model grid')
        self.grid_action.setCheckable(True)
        self.grid_action.toggled.connect(self.set_grid)
        self.axes_action = self.menu.addAction('Show origin axes')
        self.axes_action.setCheckable(True)
        self.axes_action.setChecked(True)
        self.axes_action.toggled.connect(owner.model_origin_axes.SetVisibility)
        self.axes_action.toggled.connect(owner.plotter.render)
        self.menu.addAction('Save current view…', self.save_view)
        self.menu.addAction('Manage saved views…', self.manage_views)
        self.menu.addAction('Set current view as Home', self.set_home)
        self.menu.addAction('Reset Home view', self.reset_home)
        self.menu.addAction('Orbit around selection', self.center_on_selection)
        self.set_display(self.display)

    @property
    def camera(self):
        return self.owner.camera_transition

    def set_display(self, style):
        self.display = style
        for key, action in self.style_actions.items():
            with QtCore.QSignalBlocker(action):
                action.setChecked(key == style)
        self.refresh_display()

    def refresh_display(self):
        plotter = self.owner.plotter
        actor = plotter.actors.get('main_part')
        if actor is not None:
            prop = actor.GetProperty()
            prop.SetEdgeVisibility(self.display == 'edges')
            prop.SetOpacity(.28 if self.display == 'xray' else 1.)
            if self.display in ('wireframe', 'hidden'):
                prop.SetRepresentationToWireframe()
            else:
                prop.SetRepresentationToSurface()
        if hasattr(plotter.renderer, 'SetUseHiddenLineRemoval'):
            plotter.renderer.SetUseHiddenLineRemoval(self.display == 'hidden')
        self.refresh_grid()
        plotter.render()

    def set_grid(self, visible):
        self.grid = visible
        self.refresh_grid()
        self.owner.plotter.render()

    def refresh_grid(self):
        plotter = self.owner.plotter
        manager = self.owner.action_manager
        actor = plotter.actors.get('model_layout_grid')
        if not self.grid or manager.sketch_editing:
            if actor is not None:
                actor.SetVisibility(False)
            return
        if actor is None:
            size = max(10., plotter.camera.GetParallelScale() * 5.)
            grid = pv.Plane(i_size=size, j_size=size, i_resolution=20, j_resolution=20)
            actor = plotter.add_mesh(grid, name='model_layout_grid', style='wireframe', color='#8296ac',
                                     opacity=.35, lighting=False, pickable=False, reset_camera=False, render=False)
            actor.UseBoundsOff()
        actor.SetVisibility(True)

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
            record = self.camera.snapshot()
            record['focal'] = list(target)
            if record['position'] != record['focal']:
                self.camera.restore(record, animated=True)
        else:
            self.owner.report_status('Select a vertex or face to set the orbit center.')

    def set_home(self):
        if not self.owner.action_manager.sketch_editing:
            self.camera.home_pose = self.camera.snapshot()
            self.owner.report_status('Current camera saved as Home.')

    def reset_home(self):
        self.camera.home_pose = None

    def save_view(self):
        owner = self.owner
        if owner.action_manager.sketch_editing:
            return
        name, ok = owner.panel_inputs.getText(owner.window, 'Save view', 'View name')
        name = name.strip()
        if not ok or not name:
            return
        if len(name) > 80 or len(self.named) >= 100 and name not in self.named:
            owner.report_status('Use a name up to 80 characters. A project can contain 100 saved views.')
            return
        if name in self.named and QtWidgets.QMessageBox.question(owner.window, 'Replace view', f'Replace {name}?') != QtWidgets.QMessageBox.Yes:
            return
        self.named[name] = self.camera.snapshot()
        owner.model_browser.set_named_views(self.named)

    def apply_view(self, name):
        if name in self.named and not self.owner.action_manager.sketch_editing:
            self.camera.restore(self.named[name], animated=True)

    def manage_views(self):
        owner = self.owner
        if owner.action_manager.sketch_editing:
            return
        dialog = QtWidgets.QDialog(owner.window)
        dialog.setWindowTitle('Saved views')
        layout = QtWidgets.QVBoxLayout(dialog)
        views = QtWidgets.QListWidget()
        views.addItems(self.named)
        views.setCurrentRow(0)
        layout.addWidget(views)
        row = QtWidgets.QHBoxLayout()
        layout.addLayout(row)
        pending = self.named.copy()

        def edit(command):
            item = views.currentItem()
            if item is None:
                return
            name = item.text()
            if command == 'Update from camera':
                pending[name] = self.camera.snapshot()
            elif command == 'Rename':
                updated, accepted = owner.panel_inputs.getText(owner.window, 'Rename view', 'View name', text=name)
                updated = updated.strip()
                if accepted and updated and len(updated) <= 80 and updated not in pending:
                    pending[updated] = pending.pop(name)
                    item.setText(updated)
            else:
                pending.pop(name)
                views.takeItem(views.currentRow())

        for label in ('Update from camera', 'Rename', 'Remove'):
            button = QtWidgets.QPushButton(label)
            button.clicked.connect(lambda _checked=False, label=label: edit(label))
            row.addWidget(button)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if owner.panel_inputs.exec_dialog(dialog) == QtWidgets.QDialog.Accepted:
            self.named = pending
            owner.model_browser.set_named_views(self.named)

    def snapshot(self):
        return {'camera': self.camera.snapshot(), 'home': self.camera.home_pose, 'named': self.named.copy(),
                'display': self.display, 'expanded': self.owner.model_browser.expanded_groups(), 'grid': self.grid,
                'timeline_groups': deepcopy(self.owner.timeline_groups), 'axes': self.axes_action.isChecked(),
                'sets': deepcopy(self.owner.selection_sets.sets)}

    def restore(self, data, *, restore_camera=True):
        settings = validate_document_view(data)
        self.named = settings.get('named', {})
        self.owner.timeline_groups = settings.get('timeline_groups', [])
        self.owner.selection_sets.sets = settings.get('sets', {})
        self.owner.selection_sets.refresh()
        self.camera.home_pose = settings.get('home')
        self.owner.model_browser.set_named_views(self.named)
        self.owner.model_browser.restore_expansion(settings.get('expanded', []))
        self.set_display(settings.get('display', self.owner.default_display_style()))
        self.grid_action.setChecked(settings.get('grid', False))
        self.axes_action.setChecked(settings.get('axes', True))
        if restore_camera and 'camera' in settings:
            self.camera.restore(settings['camera'])
        self.owner.apply_timeline_groups()
