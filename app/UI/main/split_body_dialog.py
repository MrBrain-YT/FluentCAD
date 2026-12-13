"""Split Body with a selected solid, cutting plane and viewport preview."""
import build123d as cad
from PySide6 import QtCore, QtWidgets
import pyvista as pv

from UI.main.extrude_dialog import ExtrudeDialog
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.body_visibility import solid_body_reference
from UI.model.split_body import split_body, splitting_plane
from UI.model.split_body_surface import extended_cylinder_tool, split_body_with_surface, split_tool_geometry
from UI.model.transforms import body_index_for_face


class SplitBodyDialog(ExtrudeDialog):
    kind = 'split_body'

    def __init__(self, manager, parent=None):
        QtWidgets.QDialog.__init__(self, parent)
        self.manager = manager
        self.source = manager.current_part
        self.graph = manager.parametric_graph
        self.bodies = list(self.source.solids())
        self.source_id = self.graph.latest_solid_id if self.graph is not None else None
        self.body_names = self.graph.body_names.get(self.source_id, ()) if self.graph is not None else ()
        self.target = 0 if len(self.bodies) == 1 else manager.selected_body_index()
        self.pick_mode = 'body' if self.target is None else None
        self.face_selection = self.preview_plane = self.preview_surface = None
        self.result_shape = self.handle = None
        self.setWindowTitle('Split Body')

        self.body_button = QtWidgets.QPushButton()
        self.body_button.clicked.connect(lambda: self.pick('body'))
        self.plane = QtWidgets.QComboBox()
        for label, normal in (('XY', (0, 0, 1)), ('XZ', (0, 1, 0)), ('YZ', (1, 0, 0))):
            self.plane.addItem(label, {'kind': 'plane', 'origin': [0, 0, 0], 'normal': list(normal)})
        for label, selection in manager.extrusion_planes():
            self.plane.addItem(label, selection)
        if self.graph is not None:
            for _, identity, name, _ in self.graph.surface_body_steps():
                self.plane.addItem(name, {'kind': 'surface', 'feature_id': identity})
        self.plane.addItem('Solid face', 'face')
        self.plane.currentIndexChanged.connect(self._plane_changed)
        self.extend = QtWidgets.QCheckBox('Extend Splitting Tool')
        self.extend.setToolTip('Extend a planar or cylindrical face beyond its trimmed edges.')
        self.extend.toggled.connect(self.update_preview)
        self.face_button = QtWidgets.QPushButton()
        self.face_button.clicked.connect(lambda: self.pick('face'))
        self.offset = self.number(0., -1000000., 1000000.)
        self.offset.valueChanged.connect(self.request_preview)
        self.controls = {'offset': self.offset}
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        self.form = QtWidgets.QFormLayout()
        self.form.addRow('Body to split', self.body_button)
        self.form.addRow('Splitting tool', self.plane)
        self.form.addRow('Face', self.face_button)
        self.form.addRow('', self.extend)
        self.form.addRow('Plane offset', self.offset)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(self.form)
        layout.addWidget(self.message)
        layout.addWidget(self.buttons)
        self.finished.connect(self.clear_preview)
        self.update_preview()

    def _plane_changed(self, *args):
        is_face = self.plane.currentData() == 'face'
        self.pick_mode = 'face' if is_face and self.face_selection is None else None
        with QtCore.QSignalBlocker(self.extend):
            self.extend.setChecked(is_face)
        self.update_preview()

    def pick(self, mode):
        self.pick_mode = None if self.pick_mode == mode else mode
        self.update_preview()

    def pick_instruction(self):
        return 'Click the solid body to split.' if self.pick_mode == 'body' else 'Click a solid face.'

    def scene_click(self):
        if self.pick_mode is None:
            return
        face, _ = self.manager._get_face_under_mouse()
        if face < 0:
            return
        if self.pick_mode == 'body':
            target = body_index_for_face(self.source, face)
            if target is None:
                return
            self.target = target
        else:
            try:
                self.face_selection = self.manager.operation_geometry_selection('face', face)
            except ValueError as exc:
                self.message.setText(str(exc))
                return
        self.pick_mode = None
        self.update_preview()

    def plane_selection(self):
        return self.face_selection if self.plane.currentData() == 'face' else self.plane.currentData()

    def _surface(self, selection):
        return split_tool_geometry(selection, self.source, self.source_id, self.body_names,
                                   self.graph.results if self.graph is not None else {})

    def use_surface_tool(self, selection):
        if selection.get('kind') == 'surface':
            return True
        if selection.get('kind') != 'face':
            return False
        return not self.extend.isChecked() or self._surface(selection).geom_type != cad.GeomType.PLANE

    def build_shape(self):
        if self.target is None:
            raise ValueError('Select the solid body to split.')
        selection = self.plane_selection()
        if selection is None:
            raise ValueError('Select a plane or surface.')
        if self.use_surface_tool(selection):
            tool = self._surface(selection)
            if self.extend.isChecked() and isinstance(tool, cad.Face) and tool.geom_type == cad.GeomType.PLANE:
                self.preview_plane = cad.Plane(tool)
            elif self.extend.isChecked() and isinstance(tool, cad.Face) and tool.geom_type == cad.GeomType.CYLINDER:
                self.preview_surface = extended_cylinder_tool(tool, self.bodies[self.target])
            else:
                self.preview_surface = tool
            return split_body_with_surface(self.source, self.target, tool, extend=self.extend.isChecked())
        self.preview_plane = splitting_plane(selection, self.offset.value(), self.source, self.source_id,
                                             self.body_names, self.graph.results if self.graph is not None else None)
        return split_body(self.source, self.target, self.preview_plane)

    def feature_parameters(self, names):
        target = solid_body_reference(self.bodies, names, self.target)
        selection = self.plane_selection()
        if self.use_surface_tool(selection):
            return {'target': target, 'surface_tool': selection, 'extend_tool': self.extend.isChecked()}
        return {'target': target, 'plane': selection, 'offset': self.offset.value()}

    def update_preview(self, *args):
        self.body_button.setText('Select in scene' if self.target is None else f'Body {self.target + 1}')
        self.face_button.setText('Select in scene' if self.face_selection is None else 'Change selected face')
        selection = self.plane_selection()
        is_face = self.plane.currentData() == 'face'
        surface_kind = is_face or isinstance(selection, dict) and selection.get('kind') == 'surface'
        self.form.setRowVisible(self.face_button, is_face)
        self.form.setRowVisible(self.extend, surface_kind)
        face = None
        if surface_kind and selection is not None:
            try:
                face = self._surface(selection)
            except ValueError:
                pass
        extendable = isinstance(face, cad.Face) and face.geom_type in (cad.GeomType.PLANE, cad.GeomType.CYLINDER)
        self.extend.setEnabled(extendable)
        if face is not None and not extendable:
            with QtCore.QSignalBlocker(self.extend):
                self.extend.setChecked(False)
        self.form.setRowVisible(self.offset, not surface_kind
                                or is_face and self.extend.isChecked() and extendable and face.geom_type == cad.GeomType.PLANE)
        self.picking_geometry = self.pick_mode is not None
        self.preview_plane = self.preview_surface = None
        self.manager.plotter.remove_actor('split_plane', render=False)
        self._update_common_preview()
        if self.preview_plane is not None:
            body = self.bodies[self.target]
            local = self.preview_plane.to_local_coords(body.center())
            center = self.preview_plane.from_local_coords((local.X, local.Y, 0.))
            size = body.bounding_box().size.length * 1.15
            mesh = pv.Plane(center=tuple(center), direction=tuple(self.preview_plane.z_dir),
                            i_size=size, j_size=size, i_resolution=1, j_resolution=1)
            actor = self.manager.plotter.add_mesh(mesh, name='split_plane', color='#e2ab63', opacity=.26,
                                                  lighting=False, pickable=False, reset_camera=False, render=False)
            actor.UseBoundsOff()
        elif self.preview_surface is not None:
            actor = self.manager.plotter.add_mesh(b123d_to_pro_mesh(self.preview_surface, .025, .16), name='split_plane',
                                                 color='#e2ab63', opacity=.32, lighting=False, pickable=False,
                                                 reset_camera=False, render=False)
            actor.UseBoundsOff()
        self._finish_preview()

    def clear_preview(self, *args):
        self.manager.plotter.remove_actor('split_plane', render=False)
        super().clear_preview(*args)
