"""Browser/viewport actions through Qt, VTK, and document serialization."""

import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

import build123d as cad
import vtk
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.camera_transition import CameraTransition
from UI.main.model_browser import ModelBrowserPanel
from UI.model.document_view import validate_document_view
from UI.model.snapshot import load_snapshot, save_snapshot


class BrowserCubeParityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def browser(self):
        viewport = QtWidgets.QWidget()
        viewport.resize(540, 410)
        panel = ModelBrowserPanel(viewport)
        tree = panel.tree
        body = tree._add_item(tree.groups['Bodies'], 'Bracket', 'box')
        tree._register_object(body, ('body', 0))
        tree.filter_objects('')
        viewport.show()
        viewport.activateWindow()
        self.addCleanup(viewport.close)
        self.app.processEvents()
        return panel, tree, body

    def test_find_shortcut_is_transient_and_escape_restores_normal_tree(self):
        panel, tree, body = self.browser()
        tree.groups['Origin'].setExpanded(True)
        tree.groups['Bodies'].setExpanded(False)
        self.assertTrue(panel.search.isHidden())
        tree.setFocus()
        QtTest.QTest.keyClick(tree, QtCore.Qt.Key_F, QtCore.Qt.ControlModifier)
        self.app.processEvents()
        self.assertTrue(panel.search.isVisible())
        panel.search.setText('Bracket')
        self.assertFalse(body.isHidden())
        self.assertTrue(tree.groups['Bodies'].isExpanded())
        self.assertTrue(tree.groups['Origin'].isHidden())
        self.assertNotIn('Bodies', tree.expanded_groups())
        QtTest.QTest.keyClick(panel.search, QtCore.Qt.Key_Escape)
        self.app.processEvents()
        self.assertTrue(panel.search.isHidden())
        self.assertFalse(tree.groups['Bodies'].isExpanded())
        self.assertTrue(tree.groups['Origin'].isExpanded())
        self.assertFalse(tree.groups['Origin'].isHidden())
        self.assertEqual(tree.query, '')

    def test_reveal_clears_filter_expands_and_scrolls_without_editing_visibility(self):
        panel, tree, body = self.browser()
        body.setCheckState(0, QtCore.Qt.Unchecked)
        panel.open_search()
        panel.search.setText('Something else')
        self.assertTrue(body.isHidden())
        panel.title.setChecked(False)
        self.assertTrue(panel.reveal_object(('body', 0)))
        self.assertTrue(panel.title.isChecked())
        self.assertTrue(panel.search.isHidden())
        self.assertFalse(body.isHidden())
        self.assertTrue(body.parent().isExpanded())
        self.assertIs(tree.currentItem(), body)
        self.assertEqual(body.checkState(0), QtCore.Qt.Unchecked)
        self.assertFalse(panel.reveal_object(('body', 1)))

    def transition(self):
        window = vtk.vtkRenderWindow()
        window.SetOffScreenRendering(True)
        window.SetSize(800, 500)
        renderer = vtk.vtkRenderer()
        window.AddRenderer(renderer)
        self.addCleanup(window.Finalize)
        source = vtk.vtkCubeSource()
        source.SetCenter(30., 0., 0.)
        source.SetXLength(12.)
        source.SetYLength(8.)
        source.SetZLength(4.)
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputConnection(source.GetOutputPort())
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        renderer.AddActor(actor)
        camera = renderer.GetActiveCamera()
        camera.SetPosition(0., -60., 0.)
        camera.SetViewUp(0., 0., 1.)
        camera.ParallelProjectionOn()
        camera.SetParallelScale(2.)
        parent = QtCore.QObject()
        transition = CameraTransition(parent, SimpleNamespace(renderer=renderer, camera=camera, render=lambda: None),
                                      SimpleNamespace(sketch_editing=False, refresh_camera_clipping=lambda: None))
        transition.animations_enabled = False
        return parent, transition, actor

    def assert_pose(self, actual, expected):
        for key in ('position', 'focal', 'up'):
            for value, desired in zip(actual[key], expected[key]):
                self.assertAlmostEqual(value, desired, places=8)
        self.assertEqual(actual['parallel'], expected['parallel'])
        for key in ('scale', 'angle'):
            self.assertAlmostEqual(actual[key], expected[key], places=8)

    def test_home_fit_is_nonmutating_until_invoked_and_uses_visible_geometry(self):
        parent, transition, actor = self.transition()
        transition.home_pose = transition.snapshot()
        transition.orient((0, 0, 1))
        prior = transition.snapshot()
        fit = transition._fit_home_pose()
        self.assertEqual(prior, transition.snapshot())
        self.assertNotEqual(fit['scale'], transition.home_pose['scale'])
        self.assertAlmostEqual(fit['focal'][0], 30.)
        transition.home_fit = True
        transition.home()
        self.assert_pose(transition.snapshot(), fit)
        self.assertAlmostEqual(transition.camera.GetDirectionOfProjection()[1], 1.)
        actor.SetVisibility(False)
        transition.orient((0, 0, 1))
        transition.home()
        self.assert_pose(transition.snapshot(), transition.home_pose)

    def test_adjacent_faces_preserve_center_scale_and_rolled_screen_axes(self):
        parent, transition, _ = self.transition()
        transition.orient((0, -1, 0))
        camera = transition.camera
        before = transition.snapshot()
        self.assertTrue(transition.step_face('right'))
        self.assertEqual(tuple(round(v) for v in camera.GetDirectionOfProjection()), (-1, 0, 0))
        self.assertEqual(tuple(round(v) for v in camera.GetViewUp()), (0, 0, 1))
        self.assertTrue(transition.step_face('left'))
        self.assert_pose(transition.snapshot(), before)
        transition.roll(1)
        self.assertTrue(transition.step_face('up'))
        self.assertEqual(tuple(round(v) for v in camera.GetDirectionOfProjection()), (-1, 0, 0))
        self.assertEqual(camera.GetFocalPoint(), tuple(before['focal']))
        self.assertAlmostEqual(camera.GetParallelScale(), before['scale'])
        transition.orient((1, -1, 1))
        pose = transition.snapshot()
        self.assertFalse(transition.step_face('up'))
        self.assertEqual(transition.snapshot(), pose)
        transition.orient((0, -1, 0))
        transition.manager.sketch_editing = True
        transition.manager.status_callback = lambda _message: None
        self.assertFalse(transition.step_face('right'))
        self.assertEqual(tuple(round(v) for v in camera.GetDirectionOfProjection()), (0, 1, 0))

    def test_fixed_home_and_saved_compatibility(self):
        parent, transition, _ = self.transition()
        transition.home_pose = transition.snapshot()
        transition.orient((0, 0, 1))
        transition.home()
        self.assert_pose(transition.snapshot(), transition.home_pose)
        self.assertNotIn('home_fit', validate_document_view({'home': transition.home_pose}))
        with self.assertRaises(ValueError):
            validate_document_view({'home_fit': True})
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'home.fcad'
            save_snapshot(path, cad.Box(1, 1, 1), [], [], view={'home': transition.home_pose, 'home_fit': True})
            record = load_snapshot(path, include_view=True)[-1]
            self.assertTrue(record['home_fit'])
            self.assertEqual(record['home'], transition.home_pose)


if __name__ == '__main__':
    unittest.main()
