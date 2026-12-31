"""Apply document lighting and canvas colors while leaving UI chrome alone."""
from PySide6 import QtCore, QtGui
import vtk

from UI.main.theme import LIGHT
from UI.model.canvas_environment import ENVIRONMENTS, environment_label, validate_canvas_environment


def _rgb(value):
    color = QtGui.QColor(value)
    return color.redF(), color.greenF(), color.blueF()


def modeling_lights(renderer):
    """Keep side faces and bores distinct from the top under parallel projection."""
    renderer.RemoveAllLights()
    kit = vtk.vtkLightKit()
    kit.SetKeyLightAngle(64., -38.)
    kit.SetKeyLightWarmth(.52)
    kit.SetKeyToFillRatio(4.)
    kit.SetKeyToHeadRatio(5.)
    kit.SetKeyToBackRatio(4.)
    kit.MaintainLuminanceOn()
    kit.AddLightsToRenderer(renderer)
    renderer.LightFollowCameraOn()
    # EnvironmentControls parks these same lights when a document uses a
    # named preset. Theme changes can safely update the parked lights too.
    return kit


def environment_icon(bottom, top):
    image = QtGui.QPixmap(32, 32)
    image.setDevicePixelRatio(2.)
    image.fill(QtCore.Qt.transparent)
    paint = QtGui.QPainter(image)
    paint.setRenderHint(QtGui.QPainter.Antialiasing)
    gradient = QtGui.QLinearGradient(0., 0., 0., 16.)
    gradient.setColorAt(0., QtGui.QColor(top))
    gradient.setColorAt(1., QtGui.QColor(bottom))
    paint.setBrush(gradient)
    paint.setPen(QtGui.QPen(QtGui.QColor('#747f8b'), .65))
    paint.drawRoundedRect(QtCore.QRectF(1.4, 1.4, 13.2, 13.2), 2., 2.)
    paint.end()
    return QtGui.QIcon(image)


class EnvironmentControls:
    def __init__(self, owner, menu, before, on_change):
        self.owner = owner
        self.renderer = owner.plotter.renderer
        self.on_change = on_change
        self.current = 'theme'
        self.applied_lighting = 'theme'
        self.theme_colors = LIGHT['canvas'], LIGHT['canvas_top']
        self.default_lights = None
        self.rig = None
        self.actions = {}
        # Insert a sibling of Visual Style rather than burying it in Preferences.
        from PySide6.QtWidgets import QMenu
        self.menu = QMenu('Environment', menu)
        menu.insertMenu(before, self.menu)
        group = QtGui.QActionGroup(self.menu)
        group.setExclusive(True)
        for key, preset in ENVIRONMENTS.items():
            if key == 'infinity_pool':
                self.menu.addSeparator()
            bottom, top = self.theme_colors if preset is None else (preset.bottom, preset.top)
            action = self.menu.addAction(environment_icon(bottom, top), environment_label(key))
            action.setCheckable(True)
            group.addAction(action)
            action.triggered.connect(lambda _checked=False, key=key: self.set(key))
            self.actions[key] = action
        self.actions['theme'].setChecked(True)

    def set_theme(self, bottom, top):
        self.theme_colors = bottom, top
        self.actions['theme'].setIcon(environment_icon(bottom, top))
        if self.current == 'theme':
            self.apply()

    def set(self, key, *, notify=True):
        key = validate_canvas_environment(key)
        changed = key != self.current
        self.current = key
        for item, action in self.actions.items():
            with QtCore.QSignalBlocker(action):
                action.setChecked(item == key)
        self.apply()
        if changed and notify:
            self.on_change()
        return changed

    def apply(self):
        preset = ENVIRONMENTS[self.current]
        colors = self.theme_colors if preset is None else (preset.bottom, preset.top)
        self.renderer.SetBackground(*_rgb(colors[0]))
        self.renderer.SetBackground2(*_rgb(colors[1]))
        self.renderer.SetGradientBackground(colors[0] != colors[1])
        if self.applied_lighting == self.current:
            return
        if self.default_lights is None:
            self.default_lights = list(self.renderer.GetLights())
        if self.rig is not None:
            self.rig.RemoveLightsFromRenderer(self.renderer)
            self.rig = None
        if preset is None:
            for light in self.default_lights:
                self.renderer.AddLight(light)
            self.default_lights = None
        else:
            for light in self.default_lights:
                self.renderer.RemoveLight(light)
            kit = vtk.vtkLightKit()
            kit.SetKeyLightIntensity(preset.key)
            kit.SetKeyLightWarmth(preset.warmth)
            kit.SetKeyLightAngle(preset.elevation, preset.azimuth)
            kit.SetKeyToFillRatio(preset.fill_ratio)
            kit.MaintainLuminanceOn()
            kit.AddLightsToRenderer(self.renderer)
            self.rig = kit
        self.applied_lighting = self.current
