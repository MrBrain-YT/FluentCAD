"""Review locally dragged physical material on a current Browser or viewport target."""
from PySide6 import QtCore, QtGui, QtWidgets

from UI.model.component_material import component_material_target, visible_component_at_body


MATERIAL_MIME = 'application/x-fluentcad-library-material'


class MaterialDragTree(QtWidgets.QTreeWidget):
    def __init__(self, material_for_drag):
        super().__init__()
        self.material_for_drag = material_for_drag
        self.drag_material = None

    def startDrag(self, supported_actions):
        material = self.material_for_drag()
        if material is None:
            return
        self.drag_material = material
        try:
            mime = QtCore.QMimeData()
            # The payload is intentionally not a material record. The target
            # uses this tree's active, validated selection, never foreign data.
            mime.setData(MATERIAL_MIME, b'1')
            drag = QtGui.QDrag(self)
            drag.setMimeData(mime)
            drag.exec(QtCore.Qt.CopyAction)
        finally:
            self.drag_material = None


class MaterialViewportTarget:
    """Resolve only visible, singly owned solid faces in the current viewport."""
    marker = 'material-library-drop-target'

    def __init__(self, owner, manager, browser):
        self.owner, self.manager, self.browser = owner, manager, browser
        self.scene = manager.plotter
        self.target_kind = 'body'
        self.target = None

    def set_target_kind(self, kind):
        if kind in ('body', 'component') and kind != self.target_kind:
            self.target_kind = kind
            self.highlight()

    def resolve(self, point):
        if self.owner.action_manager is not self.manager or self.owner.model_browser is not self.browser:
            return None
        actor = self.scene.actors.get('main_part')
        if actor is None or not actor.GetVisibility() or not actor.GetPickable():
            return None
        x,y = self.owner.scene_selection._display_point(point)
        interactor = self.scene.iren.interactor
        previous = interactor.GetEventPosition()
        interactor.SetEventPosition(round(x),round(y))
        try:
            face, _ = self.manager._get_face_under_mouse(actor)
        finally:
            interactor.SetEventPosition(*previous)
        topology = self.manager._cached_solid_topology()
        if topology is None or not 0 <= face < len(topology[1]):
            return None
        body = int(topology[1][face])
        if body < 0 or body in self.browser.hidden_bodies:
            return None
        if self.target_kind == 'component':
            resolved = visible_component_at_body(self.manager.parametric_graph, body, self.browser.hidden_bodies)
            return ('component', resolved[0]) if resolved is not None else None
        return 'body', body

    def review_indices(self, target):
        if target is None or self.owner.action_manager is not self.manager or self.owner.model_browser is not self.browser:
            return ()
        kind, identity = target
        hidden = self.browser.hidden_bodies
        if kind != self.target_kind:
            return ()
        if kind == 'body':
            part = self.manager.current_part
            return (identity,) if (part is not None and type(identity) is int
                                   and 0 <= identity < len(part.solids()) and identity not in hidden) else ()
        if kind != 'component':
            return ()
        try:
            ownership = component_material_target(self.manager.parametric_graph, identity)
        except ValueError:
            return ()
        return ownership.indices if not set(ownership.indices).intersection(hidden) else ()

    def highlight(self, target=None):
        if self.target == target:
            return
        self.target = target
        self.scene.remove_actor(self.marker, render=False)
        if indices := self.review_indices(target):
            actor = self.scene.actors.get('main_part')
            if actor is not None and actor.GetVisibility():
                faces = sorted({face for index in indices for face in self.manager.solid_body_face_ids(index)})
                mesh = self.manager._face_mesh(faces, actor)
                if mesh is not None and mesh.n_cells:
                    self.scene.add_mesh(mesh, name=self.marker, color='#ffcf65', opacity=.34,
                                        pickable=False, reset_camera=False, render=False)
        self.scene.render()


class MaterialBrowserDrop(QtCore.QObject):
    def __init__(self, browser, dialog, can_target, *, scene_target=None):
        super().__init__(dialog)
        self.browser = browser
        self.dialog = dialog
        self.can_target = can_target
        self.viewport = browser.viewport()
        self.scene_target = scene_target
        self.drop_from_viewport = False
        if scene_target is not None and dialog.viewport_drop_scope is not None:
            dialog.viewport_drop_scope.currentIndexChanged.connect(
                lambda *_: scene_target.set_target_kind(dialog.viewport_material_target_kind()))
            scene_target.set_target_kind(dialog.viewport_material_target_kind())
        surfaces = (self.viewport,) if scene_target is None else (self.viewport,scene_target.scene)
        self.drop_surfaces = tuple((widget,widget.acceptDrops()) for widget in surfaces)
        for widget,_ in self.drop_surfaces:
            widget.setAcceptDrops(True)
            widget.installEventFilter(self)
        dialog.table.setDragEnabled(True)
        dialog.table.setDragDropMode(QtWidgets.QAbstractItemView.DragDropMode.DragOnly)

    def detach(self):
        for widget, accepted in self.drop_surfaces:
            widget.removeEventFilter(self)
            widget.setAcceptDrops(accepted)
        self._highlight()
        self.dialog.table.setDragEnabled(False)

    def _highlight(self, target=None):
        if self.scene_target is not None:
            self.scene_target.highlight(target)

    def _target(self, watched, point):
        if watched is not self.viewport:
            return self.scene_target.resolve(point)
        item = self.browser.itemAt(point)
        key = item.data(0, self.browser.OBJECT_ROLE) if item is not None else None
        if isinstance(key, (list, tuple)) and len(key) == 2 and key[0] in ('body', 'component'):
            return tuple(key)
        return None

    def eventFilter(self, watched, event):
        kind = event.type()
        enter, move, drop = QtCore.QEvent.Type.DragEnter, QtCore.QEvent.Type.DragMove, QtCore.QEvent.Type.Drop
        if all(watched is not widget for widget,_ in self.drop_surfaces):
            return False
        if kind == QtCore.QEvent.Type.DragLeave:
            self._highlight()
            return False
        if kind not in (enter, move, drop):
            return False
        if not event.mimeData().hasFormat(MATERIAL_MIME) or event.source() is not self.dialog.table:
            self._highlight()
            return False
        if (self.dialog.table.drag_material is None or self.dialog.draft != self.dialog.original
                or not self.dialog.isVisible()):
            self._highlight()
            event.ignore()
            return True
        if kind != enter:
            key = self._target(watched, event.position().toPoint())
            if key is None or not self.can_target(key):
                self._highlight()
                event.ignore()
                return True
            if kind == move:
                self._highlight(key if watched is not self.viewport else None)
            else:
                self._highlight()
                self.drop_from_viewport = watched is not self.viewport
                self.dialog.material_drop = key, self.dialog.table.drag_material.copy()
        event.setDropAction(QtCore.Qt.CopyAction)
        event.accept()
        if kind == drop:
            self.dialog.reject()  # The library must close before assignment review opens.
        return True
