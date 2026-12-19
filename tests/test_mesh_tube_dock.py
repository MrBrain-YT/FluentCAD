"""VTK/Qt integration for tolerance, guarded review and source-preserving tube fit."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.mesh_ribbon import create_mesh_tab
from UI.main.mesh_scene import MeshScene
from UI.model.snapshot import load_snapshot, save_snapshot
from test_mesh_tube import tube_mesh
from test_sheet_bend_relief import StraightBendReliefDockTests as _Fixture


class MeshTubeDockTest(unittest.TestCase):
    _hosted_owner = _Fixture._hosted_owner

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_tolerance_cancel_stale_and_confirm_use_the_same_unmodified_mesh(self):
        owner = self._hosted_owner()
        owner.command_actions = {}
        owner.documents = Mock()
        original_doc = owner.documents.current
        owner.mesh_scene = MeshScene(owner.plotter)
        source = tube_mesh(uneven=.17)
        original = source.geometry.pack()
        owner.mesh_scene.install((source,))
        owner.model_browser.set_mesh_rows(owner.mesh_scene.meshes)
        actor = owner.mesh_scene.actors[source.identity]
        owner.plotter.show(auto_close=False)
        ribbon = create_mesh_tab(owner)
        self.addCleanup(ribbon.close)
        manager = owner.action_manager
        errors = []

        def accept():
            box = owner.operation_panel.hosted_buttons[2]
            for button in box.buttons():
                if box.buttonRole(button) == QtWidgets.QDialogButtonBox.AcceptRole:
                    button.click()
                    return
            raise AssertionError('The hosted panel has no accept button.')

        def review(mode):
            dialog = owner.panel_inputs.active_dialog
            try:
                self.assertEqual(dialog.objectName(), 'tubeFitReview')
                self.assertFalse(dialog.isWindow())
                self.assertGreater(owner.operation_panel.y(), owner.navigation_cube.geometry().bottom())
                self.assertTrue(any('Verified surface deviation bound' in label.text()
                                    for label in dialog.findChildren(QtWidgets.QLabel)))
                if mode == 'cancel':
                    owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Cancel).click()
                else:
                    if mode == 'switch':
                        owner.documents.current = Mock()
                    accept()
            except BaseException as exc:
                errors.append(exc)
                if dialog is not None:
                    dialog.reject()

        def configure(mode):
            dialog = owner.panel_inputs.active_dialog
            try:
                self.assertEqual(dialog.objectName(), 'meshFitTubeOptions')
                self.assertFalse(dialog.isWindow())
                limit = dialog.findChild(QtWidgets.QDoubleSpinBox, 'meshFitTubeTolerance')
                limit.setValue(.01 if mode == 'tight' else .06)
                if mode != 'tight':
                    QtCore.QTimer.singleShot(0, lambda: review(mode))
                accept()
            except BaseException as exc:
                errors.append(exc)
                if dialog is not None:
                    dialog.reject()

        for mode in ('tight', 'cancel', 'switch', 'confirm'):
            owner.documents.current = original_doc
            QtCore.QTimer.singleShot(0, lambda mode=mode: configure(mode))
            self.assertEqual(owner.mesh_commands.convert_analytic_tube(), mode == 'confirm', errors)
            self.assertFalse(errors)
            self.assertEqual(owner.mesh_scene.meshes, (source,))
            self.assertIs(owner.mesh_scene.actors[source.identity], actor)
            self.assertEqual(source.geometry.pack(), original)
            if mode != 'confirm':
                self.assertIsNone(manager.parametric_graph)
                self.assertIsNone(manager.current_part)

        solid, = manager.current_part.solids()
        self.assertAlmostEqual(solid.volume, 72. * math.pi)
        self.assertEqual(sum(f.geom_type == cad.GeomType.CYLINDER for f in solid.faces()), 2)
        with TemporaryDirectory() as loc:
            path = Path(loc, 'tube-with-source.fcad')
            save_snapshot(path, manager.current_part, [], [], feature_graph=manager.parametric_graph,
                          meshes=owner.mesh_scene.meshes)
            reopened, _, _, graph, meshes = load_snapshot(path, include_feature_graph=True, include_meshes=True)
            self.assertAlmostEqual(reopened.volume, 72. * math.pi)
            # A mesh-only project has no prior parametric history. The
            # converter inserts an exact standalone solid into that document.
            self.assertIsNone(graph)
            self.assertEqual(len(reopened.solids()), 1)
            self.assertEqual(sum(f.geom_type == cad.GeomType.CYLINDER for f in reopened.faces()), 2)
            self.assertEqual(meshes[0].geometry.pack(), original)


del _Fixture
