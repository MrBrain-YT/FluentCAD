"""Resolve a click to one visible authored chart of the selected Form chain."""

from PySide6 import QtCore, QtWidgets

from UI.main.shell_region_picker import SurfaceActorPicker
from UI.model.shell_face_region import OpenShellTopology


class FormChainChartPicker:
    """Bind the canvas pick only while the docked review requests it."""

    def __init__(self, owner, dialog, graph, shell_id, current, translate):
        self.owner, self.dialog, self.graph, self.shell_id = owner, dialog, graph, shell_id
        self.manager, self.current, self.t = owner.action_manager, current, translate
        self.scene = getattr(owner, 'surface_body_scene', None)
        self.topology = None
        self.button = QtWidgets.QPushButton(translate('Pick an original Form chart in canvas'))
        self.button.setObjectName('pickFormChainChart')
        self.button.setCheckable(True)
        self.button.setAutoDefault(False)
        dialog.layout().insertRow(1, self.button)
        self.callback = self.pick
        self.picker = SurfaceActorPicker(self.manager)
        try:
            if self.scene is not None and (source := self.scene.selection_source(graph, shell_id)) is not None:
                self.topology = OpenShellTopology(source)
        except (ValueError, RuntimeError):
            pass
        self.button.setEnabled(self._visible_sources() is not None)
        if not self.button.isEnabled():
            self.button.setToolTip(translate('Show the Form chain in a supported view or use the original chart list.'))
        self.button.toggled.connect(self.toggle)
        dialog.setProperty('cancelPickBeforeClose', True)
        dialog.cancel_geometry_pick = self.cancel

    def _visible_sources(self):
        if self.topology is None or not self.current() or self.scene.timeline_end is not None:
            return None
        if not self.topology.current(self.scene.selection_source(self.graph, self.shell_id)):
            return None
        if (meshes := getattr(self.owner, 'document_meshes', None)) is not None and meshes():
            return None
        sources = self.scene.selection_sources(self.graph)
        shown = {identity for identity, _, visible in self.scene.rows if visible}
        if not 1 <= len(sources) <= 64 or shown != {item.identity for item in sources}:
            return None
        return sources

    def toggle(self, enabled):
        if not enabled:
            self._release()
        elif (self._visible_sources() is None or self.manager.operation_scene_click is not None
              or self.manager.interaction_locked):
            self.cancel()
            self.dialog.message.setText(self.t('Show the Form chain in a supported view or use the original chart list.'))
        else:
            self.manager.operation_scene_click = self.callback
            self.manager.interaction_locked = True
            self.manager.clear_scene_hover()
            self.dialog.message.setText(self.t('Click a visible original chart. Click it again to remove it from the review.'))

    def _release(self):
        if self.manager.operation_scene_click is self.callback:
            self.manager.operation_scene_click = None
            self.manager.interaction_locked = False

    def cancel(self):
        if not self.button.isChecked():
            return False
        with QtCore.QSignalBlocker(self.button):
            self.button.setChecked(False)
        self._release()
        return True

    def close(self):
        self.cancel()
        self._release()

    def pick(self):
        sources = self._visible_sources()
        if sources is None or self.owner.panel_inputs.active_dialog is not self.dialog:
            self.cancel()
            self.dialog.message.setText(self.t('The visible Form chain changed. Use the original chart list or reopen.'))
            return
        stock = self.manager.plotter.actors.get('main_part')
        # Include every visible exact surface, so a foreground face of
        # another body cannot be mistaken for an occluded chart here.
        hit = self.picker.at_pointer(tuple(item.actor for item in sources), stock)
        if hit is None or hit[0] is not self.topology.source.actor:
            self.dialog.message.setText(self.t('No visible original Form chart was picked.'))
            return
        ids = self.topology.source.mesh.GetCellData().GetArray('face_id')
        cell = hit[1]
        if ids is None or not 0 <= cell < ids.GetNumberOfTuples():
            self.dialog.message.setText(self.t('No visible original Form chart was picked.'))
            return
        face_index = int(ids.GetValue(cell))
        if not 0 <= face_index < len(self.topology.face_sources):
            self.dialog.message.setText(self.t('No visible original Form chart was picked.'))
            return
        dpr = getattr(self.manager.plotter, 'devicePixelRatioF', lambda: 1.)()
        seams = sorted(self.topology.seam_edges(face_index))
        if self.manager._nearest_edge(self.topology.edges, seams, tolerance=5. * dpr) is not None:
            self.dialog.message.setText(self.t('Pick inside the chart, away from its shared seam.'))
            return
        chart = self.topology.face_sources[face_index]
        if chart not in self.dialog.identities:
            self.dialog.message.setText(self.t('This Form chart already has a linked ordinary surface.'))
            return
        checkbox = self.dialog.faces[self.dialog.identities.index(chart)]
        checkbox.setChecked(not checkbox.isChecked())
