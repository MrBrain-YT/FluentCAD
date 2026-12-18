"""The real VTK primary and mirror registries survive a failed mesh publication."""

import unittest
from dataclasses import replace
from unittest.mock import patch

import numpy as np
import pyvista as pv
from vtkmodules.util.numpy_support import vtk_to_numpy

from UI.main.mesh_scene import MeshScene, MeshSceneUpdateError
from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.multi_view_scene import MultiViewScene


def body(name, offset=0.):
    points = np.array([(0., 0., 0.), (4., 0., 0.), (4., 3., 0.), (0., 3., 0.)], dtype='<f8')
    points[:, 0] += offset
    faces = np.array([(0, 1, 2), (0, 2, 3)], dtype='<u4')
    identity = hashlib.sha256(name.encode('utf-8')).hexdigest()[:32]
    return MeshBody(identity, name, TriangleGeometry(points.tobytes(), faces.tobytes()))


def _painted_body(key, dx=0., *, visible=True, grouped=False):
    points = np.asarray([[dx, 0., 0.], [1. + dx, 0., 0.], [dx, 1., 0.], [1. + dx, 1., 0.]], dtype='<f8')
    faces = np.asarray([[0, 1, 2], [1, 3, 2]], dtype='<u4')
    return MeshBody(key * 32, f'Mesh {key}', TriangleGeometry(points.tobytes(), faces.tobytes()),
                    visible=visible, face_groups=np.asarray([0, 1], dtype='<u4').tobytes() if grouped else b'')


class MeshSceneAtomicTest(unittest.TestCase):
    def setUp(self):
        self.plotter = pv.Plotter(off_screen=True, window_size=(400, 300))
        self.addCleanup(self.plotter.close)
        self.scene = MeshScene(self.plotter)
        self.source = _painted_body('a', grouped=True)
        self.other = _painted_body('b', 3., visible=False)
        self.scene.install((self.source, self.other))
        self.plotter.add_mesh(pv.Sphere(radius=.2), name='unrelated', render=False, reset_camera=False)
        self.scene.actors[self.source.identity].SetPickable(True)
        self.scene.actors[self.other.identity].SetPickable(True)

    def test_group_result_review_is_visual_only_and_restores_the_original_actor(self):
        scene = self.scene
        original = scene.actors[self.source.identity]
        before = tuple(self.plotter.renderer.GetViewProps())
        capture = scene.meshes
        with scene.review_group_result(self.source, self.source.geometry, self.source.face_groups, 1):
            self.assertFalse(original.GetVisibility())
            self.assertIs(scene.meshes, capture)
            stage, = [prop for prop in self.plotter.renderer.GetViewProps() if prop not in before]
            self.assertFalse(stage.GetPickable())
            self.assertFalse(stage.GetUseBounds())
            field = stage.GetMapper().GetInput().GetCellData().GetArray('FaceGroupColor')
            np.testing.assert_array_equal(vtk_to_numpy(field)[1], (255, 215, 83))
        self.assertTrue(original.GetVisibility())
        self.assertEqual(tuple(self.plotter.renderer.GetViewProps()), before)
        self.assertIs(scene.meshes, capture)

    def test_append_add_failure_after_attachment_removes_both_new_props(self):
        scene, plotter = self.scene, self.plotter
        previous = scene.meshes
        registry = scene.actors
        existing_props = tuple(plotter.renderer.GetViewProps())
        real_add = plotter.add_actor
        b, c = _painted_body('c', 5.), _painted_body('d', 7.)

        def add(*args, **kwargs):
            result = real_add(*args, **kwargs)
            if kwargs.get('name', '').endswith(c.identity):
                raise RuntimeError('injected failure after attaching second VTK prop')
            return result

        with patch.object(plotter, 'add_actor', side_effect=add):
            with self.assertRaisesRegex(MeshSceneUpdateError, 'after attaching') as blocked:
                scene.install((*previous, b, c))
        self.assertIsInstance(blocked.exception.__cause__, RuntimeError)
        self.assertIs(scene.meshes, previous)
        self.assertIs(scene.actors, registry)
        self.assertEqual(tuple(plotter.renderer.GetViewProps()), existing_props)
        self.assertEqual(set(plotter.actors), {f'document-mesh-{item.identity}' for item in previous} | {'unrelated'})
        self.assertTrue(scene.actors[self.source.identity].GetPickable())
        self.assertFalse(scene.actors[self.other.identity].GetVisibility())
        scene.append(c)
        self.assertIn(c.identity, scene.actors)

    def test_failed_real_draw_restores_replaced_mesh_actors_colors_camera_and_mirrors(self):
        scene, plotter = self.scene, self.plotter
        quad = MultiViewScene(plotter)
        quad.set_layout('quad')
        self.addCleanup(lambda: quad.set_layout('single'))
        plotter.show(auto_close=False)
        before = scene.meshes
        registry = scene.actors
        _, report = scene.inspect(self.source.identity)
        old = registry[self.source.identity]
        original_tags = vtk_to_numpy(old.GetMapper().GetInput().GetCellData().GetArray('FaceGroupColor')).copy()
        props = tuple(plotter.renderer.GetViewProps())
        camera_pos = plotter.camera.GetPosition()
        replacement = replace(self.source, geometry=_painted_body('f', 8.).geometry,
                              face_groups=np.zeros(2, dtype='<u4').tobytes())
        addition = _painted_body('e', 10., grouped=True)
        real_render = plotter.render

        def bad_render():
            plotter.camera.SetPosition(11., 11., 11.)
            real_render()
            self.assertIsNot(old, scene.actors[self.source.identity])
            self.assertIn(addition.identity, scene.actors)
            raise RuntimeError('injected error after rendering replacement and addition')

        with self.assertRaisesRegex(MeshSceneUpdateError, 'rendering replacement'):
            scene.install((replacement, addition), display=bad_render)
        self.assertIs(scene.meshes, before)
        self.assertIs(scene.actors, registry)
        self.assertIs(scene.inspect(self.source.identity)[1], report)
        self.assertEqual(tuple(plotter.renderer.GetViewProps()), props)
        self.assertEqual(plotter.camera.GetPosition(), camera_pos)
        self.assertTrue(old.GetPickable())
        self.assertTrue(old.GetVisibility())
        self.assertFalse(registry[self.other.identity].GetVisibility())
        np.testing.assert_array_equal(vtk_to_numpy(old.GetMapper().GetInput().GetCellData().GetArray('FaceGroupColor')),
                                      original_tags)
        for pane in quad.secondary.values():
            self.assertIsNotNone(pane.mirror.actor(f'document-mesh-{self.source.identity}'))
            self.assertIsNone(pane.mirror.actor(f'document-mesh-{addition.identity}'))
            self.assertFalse(any(key.startswith('mesh-scene-transaction-') for key in pane.mirror._mirrors))

        scene.install((replacement, addition), display=real_render)
        self.assertFalse(plotter.renderer.HasViewProp(old))
        self.assertFalse(plotter.renderer.HasViewProp(registry[self.other.identity]))
        self.assertTrue(scene.actors[self.source.identity].GetPickable())
        self.assertFalse(any(key.startswith('mesh-scene-transaction-') for key in plotter.actors))

    def test_visibility_rollback_and_reentrant_mutation_are_fail_closed(self):
        scene = self.scene
        before = scene.meshes

        def reenter():
            self.assertFalse(scene.actors[self.source.identity].GetVisibility())
            scene.remove(self.other.identity)

        with self.assertRaisesRegex(MeshSceneUpdateError, 'already|in progress'):
            scene.set_visible(self.source.identity, False, display=reenter)
        self.assertIs(scene.meshes, before)
        self.assertTrue(scene.actors[self.source.identity].GetVisibility())
        self.assertTrue(scene.actors[self.source.identity].GetPickable())
        self.assertTrue(scene.set_visible(self.source.identity, False))
        self.assertFalse(scene.actors[self.source.identity].GetVisibility())

    def test_foreign_actor_name_conflict_does_not_replace_it(self):
        new = _painted_body('f')
        name = f'document-mesh-{new.identity}'
        foreign = self.plotter.add_mesh(pv.Cube(), name=name, render=False, reset_camera=False)
        before = self.scene.meshes
        with self.assertRaisesRegex(MeshSceneUpdateError, 'already in use'):
            self.scene.append(new)
        self.assertIs(self.scene.meshes, before)
        self.assertIs(self.plotter.actors[name], foreign)


class MeshPublicationAtomicTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6 import QtWidgets

        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_failed_draw_restores_original_mesh_rows_selection_and_checkbox_states(self):
        from types import SimpleNamespace
        from PySide6 import QtCore
        from UI.main.mesh_publication import publish_mesh_collection
        from UI.main.model_browser import ModelBrowser

        plotter = pv.Plotter(off_screen=True, window_size=(400, 300))
        self.addCleanup(plotter.close)
        browser = ModelBrowser()
        self.addCleanup(browser.close)
        scene = MeshScene(plotter)
        source = body('source')
        scene.install((source,))
        before = scene.meshes
        original_actor = scene.actors[source.identity]
        browser.set_mesh_rows(before)
        group = browser.groups['Mesh Bodies']
        original_row = group.child(0)
        browser.setCurrentItem(original_row)
        owner = SimpleNamespace(mesh_scene=scene, model_browser=browser)
        failures = []

        def bad_draw():
            # Assert outside the callback: scene publication wraps exceptions.
            failures.append((group.child(0).text(0), bool(scene.actors[source.identity].GetVisibility())))
            raise RuntimeError('forced draw failure')

        with self.assertRaisesRegex(MeshSceneUpdateError, 'forced draw failure'):
            publish_mesh_collection(owner, scene, before, (replace(source, name='renamed'),),
                                    display=bad_draw, record=False)
        self.assertEqual(failures, [('renamed', True)])
        self.assertIs(group.child(0), original_row)
        self.assertIs(browser.currentItem(), original_row)
        self.assertEqual(browser.selectedItems(), [original_row])
        self.assertIs(scene.meshes, before)
        self.assertIs(scene.actors[source.identity], original_actor)

        with QtCore.QSignalBlocker(browser):
            original_row.setCheckState(0, QtCore.Qt.Unchecked)
        with self.assertRaisesRegex(MeshSceneUpdateError, 'forced draw failure'):
            publish_mesh_collection(owner, scene, before, (replace(source, visible=False),),
                                    display=bad_draw, visibility_only=True, record=False)
        self.assertEqual(failures[-1], ('source', False))
        self.assertEqual(original_row.checkState(0), QtCore.Qt.Checked)
        self.assertTrue(original_actor.GetVisibility())
        self.assertIs(scene.meshes, before)
