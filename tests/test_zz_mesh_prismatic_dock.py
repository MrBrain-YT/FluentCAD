"""Integration of prismatic fits with the actual Qt/VTK review and Timeline."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.mesh_ribbon import create_mesh_tab
from UI.main.mesh_scene import MeshScene
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot
from test_mesh_cone_fit import cone_fixture
from test_mesh_sphere_fit import sphere_fixture
from test_mesh_polygonal_prism import polygon_fixture
from test_mesh_torus_fit import torus_fixture
from test_parts_list import host_viewport_forms
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_zz_mesh_axial import axial_fixture
from test_zz_mesh_prism_fit import prism_fixture


class PrismaticDockTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def owner(self, source):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        owner.plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(owner.plotter.close)
        self.addCleanup(self.close_owner, owner)
        host_viewport_forms(owner)
        owner.action_manager = ActionManager(owner.plotter)
        owner.action_manager.document_units = 'cm'
        owner.command_actions = {}
        owner.documents = Mock()
        owner.settings = None
        owner.report_status = Mock()
        owner.update_tool_state = Mock()
        owner.mesh_scene = MeshScene(owner.plotter)
        owner.mesh_scene.install((source,))
        owner.model_browser.set_mesh_rows(owner.mesh_scene.meshes)
        owner.action_manager.timeline_callback = lambda: owner.model_browser.refresh(owner.action_manager)
        owner.plotter.show(auto_close=False)
        ribbon = create_mesh_tab(owner)
        self.addCleanup(dispose_viewport_test_widget, ribbon)
        return owner

    @staticmethod
    def close_owner(owner):
        owner.action_manager.timeline_callback = lambda: None
        owner.window.close()
        dispose_viewport_test_widget(owner.window)
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)

    def interact(self, owner, mode, action, original_doc):
        seen = []
        failures = []
        timer = QtCore.QTimer(owner.window)
        timer.setInterval(10)
        safety = QtCore.QTimer(owner.window)
        safety.setSingleShot(True)

        def stop():
            if panel := owner.panel_inputs.active_dialog:
                panel.reject()

        def apply_buttons(accept):
            buttons = owner.operation_panel.hosted_buttons[2]
            if not accept:
                buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()
                return
            for button in buttons.buttons():
                if buttons.buttonRole(button) == QtWidgets.QDialogButtonBox.AcceptRole:
                    button.click()
                    return
            self.fail('No hosted Accept button')

        def step():
            panel = owner.panel_inputs.active_dialog
            if panel is None or panel.objectName() not in ('meshPrismaticOptions', 'meshPrismaticReview'):
                return
            marker = panel.objectName()
            if marker in seen:
                return
            try:
                seen.append(marker)
                self.assertFalse(panel.isWindow())
                self.assertGreater(owner.operation_panel.y(), owner.navigation_cube.geometry().bottom())
                if marker == 'meshPrismaticOptions':
                    panel.mode.setCurrentIndex(panel.mode.findData(mode))
                    self.assertTrue(panel.limit.suffix().endswith('cm'))
                    panel.limit.setValue(.0001 if action == 'tight' else .03)
                    apply_buttons(True)
                    return
                preview, = [actor for name, actor in owner.plotter.actors.items()
                            if name.startswith('mesh-prismatic-preview-')]
                self.assertFalse(preview.GetPickable())
                self.assertFalse(preview.GetUseBounds())
                self.assertTrue(owner.action_manager.interaction_locked)
                listing, = panel.findChildren(QtWidgets.QListWidget)
                self.assertGreater(listing.count(), 0)
                self.assertTrue(any('Verified surface deviation bound' in label.text()
                                    for label in panel.findChildren(QtWidgets.QLabel)))
                if mode == 'automatic':
                    self.assertTrue(any('Automatic fit: Closed sphere' in label.text()
                                        for label in panel.findChildren(QtWidgets.QLabel)))
                if action == 'switch':
                    owner.documents.current = Mock()
                apply_buttons(action != 'cancel')
            except BaseException as error:
                failures.append(error)
                panel.reject()

        owner.documents.current = original_doc
        timer.timeout.connect(step)
        safety.timeout.connect(stop)
        timer.start()
        safety.start(10000)
        try:
            actual = owner.mesh_commands.convert_prismatic()
        finally:
            timer.stop()
            safety.stop()
            dispose_viewport_test_widget(timer)
            dispose_viewport_test_widget(safety)
        if failures:
            raise failures[0]
        self.assertEqual(seen, ['meshPrismaticOptions'] if action == 'tight'
                         else ['meshPrismaticOptions', 'meshPrismaticReview'])
        self.assertFalse(any(name.startswith('mesh-prismatic-preview-') for name in owner.plotter.actors))
        self.assertFalse(owner.action_manager.interaction_locked)
        return actual

    def test_worker_options_preview_cancel_stale_and_atomic_add_preserve_source(self):
        source = axial_fixture()
        owner = self.owner(source)
        before, actor = source.geometry.pack(), owner.mesh_scene.actors[source.identity]
        original_doc = owner.documents.current
        for action in ('tight', 'cancel', 'switch', 'confirm'):
            with self.subTest(action=action):
                self.assertEqual(self.interact(owner, 'axial', action, original_doc), action == 'confirm')
                self.assertIs(owner.mesh_scene.actors[source.identity], actor)
                self.assertEqual(owner.mesh_scene.meshes, (source,))
                self.assertEqual(source.geometry.pack(), before)
                if action != 'confirm':
                    self.assertIsNone(owner.action_manager.current_part)
        self.assertTrue(owner.action_manager.undo_solid())
        self.assertIsNone(owner.action_manager.current_part)
        self.assertTrue(owner.action_manager.redo_solid())
        self.assertGreater(owner.action_manager.current_part.volume, 0)
        self.assertIs(owner.mesh_scene.actors[source.identity], actor)

    def test_verified_prism_adds_one_native_feature_to_existing_history_and_reopens(self):
        source = prism_fixture()
        owner = self.owner(source)
        seed = Feature.create('Existing block', 'primitive', {
            'type': 'box', 'dimensions': [2., 3., 4.], 'position': [35., 0., 0.]})
        manager = owner.action_manager
        manager.install_parametric_graph(FeatureGraph([seed]), reset_history=True)
        graph, original_doc = manager.parametric_graph, owner.documents.current
        self.assertTrue(self.interact(owner, 'prism', 'confirm', original_doc))
        published = manager.parametric_graph
        self.assertEqual(published.features[0], seed)
        self.assertEqual(len(published.features), 2)
        self.assertEqual(published.features[-1].kind, 'frozen_body')
        solids = published.latest_solid.solids()
        self.assertEqual(len(solids), 2)
        recovered = max(solids, key=lambda solid: solid.volume)
        self.assertEqual(sum(f.geom_type == cad.GeomType.CYLINDER for f in recovered.faces()), 2)
        with TemporaryDirectory() as folder:
            path = Path(folder, 'prismatic.fcad')
            save_snapshot(path, published.latest_solid, [], [], feature_graph=published, meshes=(source,))
            _, _, _, loaded, meshes = load_snapshot(path, include_feature_graph=True, include_meshes=True)
        self.assertEqual(loaded.to_data(), published.to_data())
        self.assertEqual(meshes[0].geometry.pack(), source.geometry.pack())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())

    def test_sphere_mode_previews_before_commit_and_undo_leaves_the_mesh(self):
        source = sphere_fixture()
        owner = self.owner(source)
        manager = owner.action_manager
        original_doc = owner.documents.current
        self.assertFalse(self.interact(owner, 'sphere', 'cancel', original_doc))
        self.assertIsNone(manager.current_part)
        self.assertTrue(self.interact(owner, 'sphere', 'confirm', original_doc))
        solid, = manager.current_part.solids()
        self.assertEqual([face.geom_type for face in solid.faces()], [cad.GeomType.SPHERE])
        self.assertTrue(manager.undo_solid())
        self.assertIsNone(manager.current_part)
        self.assertEqual(owner.mesh_scene.meshes, (source,))

    def test_automatic_reports_the_verified_mode_and_leaves_no_shape_on_tight_or_cancelled_fit(self):
        source=sphere_fixture()
        owner=self.owner(source)
        manager=owner.action_manager
        document=owner.documents.current
        baseline=owner.mesh_scene.meshes
        self.assertFalse(self.interact(owner,'automatic','tight',document))
        self.assertIn('exceeds tolerance',owner.report_status.call_args.args[0])
        self.assertFalse(self.interact(owner,'automatic','cancel',document))
        self.assertIsNone(manager.current_part)
        self.assertTrue(self.interact(owner,'automatic','confirm',document))
        solid,=manager.current_part.solids()
        self.assertEqual([face.geom_type for face in solid.faces()],[cad.GeomType.SPHERE])
        self.assertTrue(manager.undo_solid())
        self.assertIsNone(manager.current_part)
        self.assertIs(owner.mesh_scene.meshes,baseline)

    def test_true_apex_fit_is_available_from_the_same_review_panel(self):
        source = cone_fixture(placed=True)
        owner = self.owner(source)
        manager = owner.action_manager
        self.assertTrue(self.interact(owner, 'cone', 'confirm', owner.documents.current))
        solid, = manager.current_part.solids()
        self.assertCountEqual([face.geom_type for face in solid.faces()], [cad.GeomType.CONE, cad.GeomType.PLANE])
        self.assertEqual(owner.mesh_scene.meshes, (source,))

    def test_torus_grid_preview_creates_one_native_toroidal_face(self):
        source = torus_fixture(placed=True)
        owner = self.owner(source)
        manager = owner.action_manager
        self.assertFalse(self.interact(owner, 'torus', 'tight', owner.documents.current))
        self.assertTrue(self.interact(owner, 'torus', 'confirm', owner.documents.current))
        solid, = manager.current_part.solids()
        self.assertEqual([face.geom_type for face in solid.faces()], [cad.GeomType.TORUS])
        self.assertEqual(owner.mesh_scene.meshes, (source,))

    def test_concave_prism_preview_commits_native_solid_with_through_holes(self):
        source = polygon_fixture(placed=True)
        owner = self.owner(source)
        manager = owner.action_manager
        self.assertTrue(self.interact(owner, 'polygonal', 'confirm', owner.documents.current))
        solid, = manager.current_part.solids()
        self.assertAlmostEqual(solid.volume, 380., places=5)
        self.assertEqual(len(solid.faces()), 16)
        self.assertEqual(owner.mesh_scene.meshes, (source,))

    def test_ribbon_key_and_localized_caption_exist(self):
        source = prism_fixture()
        owner = self.owner(source)
        self.assertIn('mesh_convert_prismatic', owner.mesh_commands.SOURCE_COMMANDS)
        self.assertIn('mesh_convert_prismatic', owner.command_actions)
