"""Native VTK face picks and actual hosted Joint Origin Ctrl snap workflow."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

import build123d as cad
import math
from PySide6 import QtCore, QtWidgets

from UI.main.joint_origin_snap import JointOriginSnapDialog, cylindrical_joint_snaps, face_joint_snaps, shape_indices
from UI.main.view_controls import cube_navigation_allowed
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_origin import JOINT_CIRCLE_CENTER, JOINT_FACE_CENTER, JOINT_ORIGIN, live_joint_frame
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_bend_relief import StraightBendReliefDockTests as _Fixture


class JointOriginCtrlSnapTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    _hosted_owner = _Fixture._hosted_owner

    def test_exact_trimmed_faces_do_not_offer_an_origin_inside_a_hole(self):
        shape = cad.Solid.make_box(20., 14., 6.).cut(
            cad.Solid.make_cylinder(2., 6., cad.Plane(origin=(10., 7., 0.))))
        faces, vertices = tuple(shape.faces()), tuple(shape.vertices())
        top = next(i for i, face in enumerate(faces)
                   if face.geom_type == cad.GeomType.PLANE and abs(face.center().Z - 6.) < 1.e-7)
        curved = next(i for i, face in enumerate(faces) if face.geom_type == cad.GeomType.CYLINDER)
        snaps = face_joint_snaps(faces[top], top, shape_indices(vertices))
        self.assertTrue(snaps)
        self.assertTrue(all(s.kind == JOINT_ORIGIN and s.xyz[2] == 6. for s in snaps))
        self.assertEqual(face_joint_snaps(faces[curved], curved, shape_indices(vertices)), ())

    def test_one_preselected_face_or_circle_stages_exact_origin_and_can_be_cleared(self):
        owner = self._hosted_owner()
        manager = owner.action_manager
        cylinder = Feature.create('Blank', 'primitive', {'type': 'cylinder', 'dimensions': [3., 8.]})
        graph = FeatureGraph([cylinder])
        manager.install_parametric_graph(graph, reset_history=True)
        faces = tuple(manager.current_part.faces())
        face = next(i for i, item in enumerate(faces) if item.geom_type == cad.GeomType.PLANE)
        edge = next(i for i, item in enumerate(manager.current_part.edges())
                    if item.geom_type == cad.GeomType.CIRCLE and item.is_closed)
        dialog = JointOriginSnapDialog(owner, lambda **_: True)
        try:
            manager.selected_face_ids.add(face)
            dialog.prime()
            self.assertEqual(dialog.staged[0], JOINT_FACE_CENTER)
            self.assertEqual(dialog.selected.index, face)
            self.assertTrue(dialog.ok.isEnabled())
            dialog.reselect.click()
            self.assertIsNone(dialog.staged)
            self.assertIsNone(dialog.selected)
            self.assertFalse(dialog.ok.isEnabled())
            manager.selected_edge_indices.add(edge)
            dialog.prime()
            self.assertIsNone(dialog.staged, 'Ambiguous mixed preselection must not choose a point.')
            manager.selected_face_ids.clear()
            dialog.prime()
            self.assertEqual(dialog.staged[0], JOINT_CIRCLE_CENTER)
            self.assertEqual(dialog.selected.index, edge)
            self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        finally:
            manager.selected_face_ids.clear()
            manager.selected_edge_indices.clear()
            dialog.clear()
            dialog.deleteLater()

    def test_real_dock_native_hover_ctrl_pin_cancel_and_one_undo_archive(self):
        owner = self._hosted_owner()
        owner.view_menu = QtWidgets.QMenu(owner.window)
        owner.file_menu = QtWidgets.QMenu(owner.window)
        owner.global_actions = []
        owner.tool_tabs_widgets = {}
        owner.command_actions = {key: owner.view_menu.addAction(key) for key in ('fit', 'projection')}
        owner.tool_tabs = QtWidgets.QTabWidget(owner.window)
        owner.shortcuts = []
        owner.documents = SimpleNamespace(current=object(), refresh=lambda: None)
        document = owner.documents.current
        ribbon = owner.create_solid_tab()
        self.addCleanup(ribbon.close)
        action = owner.command_actions['joint_origin']

        manager, plotter = owner.action_manager, owner.plotter
        box = Feature.create('Bracket', 'primitive', {'type': 'box', 'dimensions': [16., 12., 8.]})
        graph = FeatureGraph([box])
        manager.install_parametric_graph(graph, reset_history=True)
        plotter.show(auto_close=False)
        plotter.camera_position = [(38., -36., 30.), (8., 6., 4.), (0, 0, 1)]
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 16.
        plotter.render()
        iren = plotter.iren.interactor
        faces = tuple(manager.current_part.faces())

        def move(point, ctrl=False, *, click=False):
            renderer = plotter.renderer
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            iren.SetEventInformation(round(x), round(y), int(ctrl), 0, '0', 0, '')
            # Call the same dispatcher as native mouse events using the actual
            # renderer cursor and the actual VTK B-rep face-id picker.
            manager._on_click() if click else manager._on_hover()

        top = next(i for i, face in enumerate(faces) if face.normal_at().Z > .9)
        front = next(i for i, face in enumerate(faces) if face.normal_at().Y < -.9)
        a, b = tuple(faces[top].center()), tuple(faces[front].center())
        errors = []

        def drive(mode):
            dialog = owner.panel_inputs.active_dialog
            try:
                self.assertIsInstance(dialog, JointOriginSnapDialog)
                self.assertFalse(dialog.isWindow())
                self.assertGreater(owner.operation_panel.y(), owner.navigation_cube.geometry().bottom())
                self.assertTrue(cube_navigation_allowed(owner))
                self.assertFalse(dialog.ok.isEnabled())
                move(a)
                self.assertEqual(dialog.face, top)
                self.assertEqual(len(dialog.snaps), 5)
                marker = plotter.actors['joint-origin-snap-candidates']
                self.assertFalse(marker.GetPickable())
                move(b, True)
                self.assertEqual(manager._get_face_under_mouse()[0], front)
                self.assertEqual(dialog.face, top)
                self.assertFalse(dialog.pin_status.isHidden())
                self.assertIs(plotter.actors['joint-origin-snap-candidates'], marker)
                move(b, True, click=True)
                self.assertFalse(dialog.ok.isEnabled(), 'Ctrl must not select the adjacent face on click')
                move(b)
                self.assertEqual(dialog.face, front)
                self.assertTrue(dialog.pin_status.isHidden())
                move(a)
                snap = next(s for s in dialog.snaps if s.kind == JOINT_ORIGIN) if mode == 'cancel' else next(
                    s for s in dialog.snaps if s.kind == JOINT_FACE_CENTER)
                move(snap.xyz, True, click=True)
                self.assertEqual(dialog.selected, snap)
                self.assertTrue(dialog.ok.isEnabled())
                self.assertFalse(manager.selected_face_ids or manager.selected_vertices)
                self.assertIs(manager.parametric_graph, graph)
                dialog.name.setText('Bend locator')
                if mode == 'stale':
                    # The review closes normally, then the tab changes before
                    # the command can commit its staged frame.
                    dialog.accepted.connect(lambda: setattr(owner.documents, 'current', object()))
                button = QtWidgets.QDialogButtonBox.Cancel if mode == 'cancel' else QtWidgets.QDialogButtonBox.Ok
                owner.operation_panel.hosted_buttons[2].button(button).click()
            except BaseException as exc:
                errors.append(exc)
                if dialog is not None:
                    dialog.reject()

        for mode in ('cancel', 'stale', 'accept'):
            QtCore.QTimer.singleShot(0, lambda mode=mode: drive(mode))
            action.trigger()
            if errors:
                raise errors[0]
            self.assertFalse(manager.interaction_locked)
            self.assertIsNone(manager.operation_scene_hover)
            self.assertIsNone(manager.operation_scene_click)
            self.assertFalse({'joint-origin-snap-selected', 'joint-origin-snap-candidates'} & plotter.actors.keys())
            if mode != 'accept':
                self.assertIs(manager.parametric_graph, graph)
                self.assertFalse(manager.graph_undo)
                owner.documents.current = document
        result = manager.parametric_graph
        anchor = result.features[-1]
        self.assertEqual(anchor.name, 'Bend locator')
        self.assertEqual(anchor.kind, JOINT_FACE_CENTER)
        self.assertEqual(tuple(live_joint_frame(result, anchor.id).origin), a)
        self.assertIs(manager.current_part, graph.latest_solid)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.features, graph.features)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.features[-1], anchor)
        with tempfile.TemporaryDirectory() as loc:
            path = Path(loc) / 'snapped.fcad'
            save_snapshot(path, result.latest_solid, [], [], feature_graph=result)
            _, _, _, loaded = load_snapshot(path, include_feature_graph=True)
            self.assertEqual(tuple(live_joint_frame(loaded, anchor.id).origin), a)

    def test_ctrl_reveals_exact_rims_of_a_bore_and_uses_actual_hidden_rim(self):
        from UI.model.legacy_conversion import encode_body

        owner = self._hosted_owner()
        manager, plotter = owner.action_manager, owner.plotter
        hole = cad.Solid.make_box(20., 14., 9.).cut(
            cad.Solid.make_cylinder(4., 9., cad.Plane(origin=(10., 7., 0.))))
        stock = Feature.create('Bored block', 'frozen_body', {'brep': encode_body(hole)})
        graph = FeatureGraph([stock])
        manager.install_parametric_graph(graph, reset_history=True)
        plotter.show(auto_close=False)
        plotter.camera_position = [(33., 7., 48.), (10., 7., 4.5), (0, 1, 0)]
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 13.
        plotter.render()
        iren = plotter.iren.interactor
        faces = tuple(manager.current_part.faces())
        index, = [i for i, face in enumerate(faces) if face.geom_type == cad.GeomType.CYLINDER]
        snaps = cylindrical_joint_snaps(faces[index], shape_indices(manager.current_part.edges()))
        self.assertEqual({s.xyz for s in snaps}, {(10., 7., 0.), (10., 7., 9.)})
        sector = max((f for f in cad.Solid.make_cylinder(4., 9., angle=180.).faces()
                      if f.geom_type == cad.GeomType.CYLINDER), key=lambda f: f.area)
        self.assertEqual(cylindrical_joint_snaps(sector, shape_indices(sector.edges())), ())

        def position(world, ctrl=False):
            renderer = plotter.renderer
            renderer.SetWorldPoint(*world, 1.)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            iren.SetEventInformation(round(x), round(y), int(ctrl), 0, '0', 0, '')
            return manager._get_face_under_mouse()[0]

        errors, overlay_actors = [], []

        def drive():
            dialog = owner.panel_inputs.active_dialog
            try:
                self.assertIsInstance(dialog, JointOriginSnapDialog)
                visible = next(point for z in (2., 4., 6., 8.) for k in range(24)
                               if position(point := (10. + 4. * math.cos(k * math.tau / 24),
                                                     7. + 4. * math.sin(k * math.tau / 24), z)) == index)
                manager._on_hover()
                self.assertEqual(dialog.face, index)
                self.assertFalse(dialog.through)
                position(visible, True)
                manager._on_hover()
                renderer, markers = dialog.through['joint-origin-snap-candidates']
                overlay_actors.append((renderer, markers))
                self.assertFalse(markers.GetPickable())
                self.assertEqual(markers.GetMapper().GetInput().GetNumberOfPoints(), 2)
                self.assertTrue(renderer.HasViewProp(markers))
                hidden = (10., 7., 0.)
                self.assertNotEqual(position(hidden, True), -1, 'nearer geometry occludes the lower center')
                self.assertGreater(math.dist(tuple(manager.cell_picker.GetPickPosition()), hidden), 1.)
                manager._on_click()
                self.assertEqual(dialog.selected.xyz, hidden)
                self.assertEqual(dialog.selected.kind, JOINT_CIRCLE_CENTER)
                overlay_actors.append(dialog.through['joint-origin-snap-selected'])
                owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok).click()
            except BaseException as exc:
                errors.append(exc)
                if dialog is not None:
                    dialog.reject()

        QtCore.QTimer.singleShot(0, drive)
        accepted = owner.create_joint_origin()
        if errors:
            raise errors[0]
        self.assertTrue(accepted)
        self.assertTrue(all(not renderer.HasViewProp(actor) for renderer, actor in overlay_actors))
        self.assertIs(manager.current_part, graph.latest_solid)
        self.assertAlmostEqual(manager.current_part.volume, hole.volume)
        built = manager.parametric_graph
        anchor = built.features[-1]
        self.assertEqual(tuple(live_joint_frame(built, anchor.id).origin), (10., 7., 0.))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.features, graph.features)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.features[-1].kind, JOINT_CIRCLE_CENTER)

del _Fixture
