"""Render and configure the model layout grid without changing sketch coordinates."""
import math
import weakref

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid
import vtk

from UI.model.document_units import LENGTH_UNITS
from UI.model.layout_grid import (MAJOR_MAX, MAJOR_MIN, SNAP_MAX, SNAP_MIN, plan_grid,
                                 validate_layout_grid, validate_snap_increment)


def layout_grid_plan(renderer, state, manager, *, include_hidden=False):
    if (not state.grid and not include_hidden) or manager.sketch_editing:
        return None
    width, height = renderer.GetSize()
    if width <= 0 or height <= 0:
        return None
    camera = renderer.GetActiveCamera()
    aspect = width / height
    half = (camera.GetParallelScale() if camera.GetParallelProjection() else
            camera.GetDistance() * math.tan(math.radians(camera.GetViewAngle()) / 2))
    if not camera.GetParallelProjection() and camera.GetUseHorizontalViewAngle():
        half /= aspect
    unit = LENGTH_UNITS.get(manager.document_units, 1.)
    settings = state.layout_grid
    if (locked := getattr(state, 'grid_lock_mm', None)) is not None:
        count = settings['subdivisions']
        settings = {'mode': 'fixed', 'major_mm': locked * count, 'subdivisions': count}
    return plan_grid(settings, camera.GetFocalPoint()[:2], (half * aspect, half),
                     height, unit_scale=unit)


def _dark(renderer):
    return sum(weight * component for weight, component in zip((.2126, .7152, .0722),
                                                                renderer.GetBackground())) < .45


def _line_mesh(plan, major):
    points = [point for start, end, is_major in plan.segments() if is_major == major for point in (start, end)]
    return pv.line_segments_from_points(np.asarray(points))


class SecondaryLayoutGrid:
    """A pane's grid uses that pane's camera and never enters the pick mesh."""

    def __init__(self, renderer):
        self.renderer = renderer
        self.last = None
        self.dark = None
        self.actors = {}

    def refresh(self, state, manager):
        plan = layout_grid_plan(self.renderer, state, manager)
        dark = _dark(self.renderer)
        if plan == self.last and dark == self.dark:
            return False
        for name, major, light, evening, opacity, weight in LayoutGridOverlay.PARTS:
            actor = self.actors.get(name)
            if plan is None or not major and plan.major_every == 1:
                if actor is not None:
                    actor.VisibilityOff()
                continue
            if actor is None:
                actor = self.actors[name] = vtk.vtkActor()
                actor.SetMapper(vtk.vtkPolyDataMapper())
                actor.PickableOff()
                actor.UseBoundsOff()
                style = actor.GetProperty()
                style.LightingOff()
                style.SetOpacity(opacity)
                style.SetLineWidth(weight)
                self.renderer.AddActor(actor)
            if plan != self.last:
                actor.GetMapper().SetInputData(_line_mesh(plan, major))
            actor.GetProperty().SetColor(*pv.Color(evening if dark else light).float_rgb)
            actor.VisibilityOn()
        self.last, self.dark = plan, dark
        return True

    def close(self):
        for actor in self.actors.values():
            self.renderer.RemoveActor(actor)
        self.actors.clear()
        self.last = self.dark = None


class LayoutGridOverlay(QtCore.QObject):
    PARTS = (('model_layout_grid', True, '#768ea7', '#9eb6cd', .48, 1.1),
             ('model_layout_grid_minor', False, '#8296ac', '#8ca7c2', .27, 1.0))

    def __init__(self, owner, state):
        super().__init__(owner.window)
        self.owner = owner
        self.state = state
        self.last = None
        self.dark_canvas = None
        self.pending = QtCore.QTimer(self)
        self.pending.setSingleShot(True)
        self.pending.setInterval(25)
        self.pending.timeout.connect(self.refresh_and_render)
        owner.window.installEventFilter(self)
        overlay = weakref.ref(self)
        camera = owner.plotter.camera

        def changed(_camera, _event):
            current = overlay()
            if current is not None and isValid(current) and current.state.grid and not current.pending.isActive():
                current.pending.start()

        observer = camera.AddObserver('ModifiedEvent', changed)
        self.destroyed.connect(lambda: camera.RemoveObserver(observer))

    def eventFilter(self, watched, event):
        if (event.type() == QtCore.QEvent.Resize and (owner := getattr(self, 'owner', None)) is not None
                and watched is owner.window and self.state.grid):
            self.pending.start()
        return super().eventFilter(watched, event)

    def refresh_and_render(self):
        if self.refresh():
            self.owner.plotter.render()

    def refresh(self):
        owner, state = self.owner, self.state
        plotter = owner.plotter
        # The queued camera refresh can arrive after PyVista has closed its
        # renderer and discarded the actor registry, even while Qt survives.
        actors = getattr(plotter, 'actors', None)
        if actors is None:
            return False
        plan = layout_grid_plan(plotter.renderer, state, owner.action_manager)
        changed = False
        dark = _dark(plotter.renderer) if plan is not None else False
        for name, major, light_color, dark_color, opacity, weight in self.PARTS:
            color = dark_color if dark else light_color
            actor = actors.get(name)
            if plan is None:
                if actor is not None and actor.GetVisibility():
                    actor.SetVisibility(False)
                    changed = True
                continue
            if not major and plan.major_every == 1:
                if actor is not None:
                    plotter.remove_actor(name, render=False)
                    changed = True
                continue
            if plan != self.last or actor is None:
                line_mesh = _line_mesh(plan, major)
                actor = plotter.add_mesh(line_mesh, name=name, color=color, opacity=opacity, line_width=weight,
                                         lighting=False, pickable=False, reset_camera=False, render=False)
                actor.UseBoundsOff()
                changed = True
            elif dark != self.dark_canvas:
                actor.GetProperty().SetColor(*pv.Color(color).float_rgb)
                changed = True
            if not actor.GetVisibility():
                actor.SetVisibility(True)
                changed = True
        if plan is not None:
            self.last = plan
            self.dark_canvas = dark
        return changed


class LayoutGridDialog(QtWidgets.QDialog):
    def __init__(self, grid, unit, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Grid Settings')
        self.scale = LENGTH_UNITS[unit]
        layout = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        self.mode = QtWidgets.QComboBox()
        self.mode.addItem('Adaptive', 'adaptive')
        self.mode.addItem('Fixed', 'fixed')
        self.mode.setCurrentIndex(self.mode.findData(grid['mode']))
        form.addRow('Spacing', self.mode)
        self.major = QtWidgets.QDoubleSpinBox()
        self.major.setDecimals(8)
        self.major.setRange(MAJOR_MIN / self.scale, MAJOR_MAX / self.scale)
        self.major.setSuffix(' ' + unit)
        self.major.setValue(grid['major_mm'] / self.scale)
        form.addRow('Major Grid Spacing', self.major)
        self.minor = QtWidgets.QSpinBox()
        self.minor.setRange(1, 20)
        self.minor.setValue(grid['subdivisions'])
        form.addRow('Subdivisions', self.minor)
        layout.addLayout(form)
        self.note = QtWidgets.QLabel()
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.mode.currentIndexChanged.connect(self.update_controls)
        self.update_controls()

    def update_controls(self):
        fixed = self.mode.currentData() == 'fixed'
        self.major.setEnabled(fixed)
        self.minor.setEnabled(fixed)
        self.note.setText('Spacing follows the document units. The sketch snap increment is separate.'
                          if fixed else 'The layout grid scales as you zoom. The sketch snap increment is separate.')

    def settings(self):
        major = max(MAJOR_MIN, min(MAJOR_MAX, self.major.value() * self.scale))
        return validate_layout_grid({'mode': self.mode.currentData(), 'major_mm': major,
                                     'subdivisions': self.minor.value()})


class SnapIncrementDialog(QtWidgets.QDialog):
    """Choose whether this document follows the global Sketch increment."""
    def __init__(self, value, default, unit, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Sketch Snap Increment')
        self.scale = LENGTH_UNITS[unit]
        layout = QtWidgets.QVBoxLayout(self)
        self.inherit = QtWidgets.QCheckBox('Use the default sketch increment')
        self.inherit.setChecked(value is None)
        layout.addWidget(self.inherit)
        self.increment = QtWidgets.QDoubleSpinBox()
        self.increment.setDecimals(8)
        self.increment.setRange(SNAP_MIN / self.scale, SNAP_MAX / self.scale)
        self.increment.setSuffix(' ' + unit)
        self.increment.setValue((default if value is None else value) / self.scale)
        self.increment.setAccessibleName('Sketch Snap Increment')
        self.increment.setEnabled(value is not None)
        self.inherit.toggled.connect(lambda enabled: self.increment.setEnabled(not enabled))
        layout.addWidget(self.increment)
        note = QtWidgets.QLabel('This only changes snapping in sketches, not the layout grid.')
        note.setWordWrap(True)
        layout.addWidget(note)
        footer = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        footer.accepted.connect(self.accept)
        footer.rejected.connect(self.reject)
        layout.addWidget(footer)

    def value(self):
        if self.inherit.isChecked():
            return None
        return validate_snap_increment(max(SNAP_MIN, min(SNAP_MAX, self.increment.value() * self.scale)))
