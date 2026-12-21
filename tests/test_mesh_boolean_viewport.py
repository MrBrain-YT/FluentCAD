"""Boolean review publishes a verified world result without moving either input."""
import unittest

import numpy as np
from PySide6 import QtWidgets

from UI.main.mesh_boolean_dialog import run_mesh_boolean
from UI.main.mesh_ribbon import MeshCommands
from UI.model.component_rigid_motion import RootRigidMotion
from UI.model.mesh_component_document import MeshComponentFrames, attach_mesh_import, project_mesh
from test_component_placement import fixture
from test_document_mesh_boolean import box_mesh
from test_mesh_component_document import move_rigid
import test_mesh_volume_selection as volume_fixture


class MeshBooleanViewportTest(unittest.TestCase):
    def setUp(self):
        volume_fixture.MeshVolumeViewportTest.setUpClass()
        volume_fixture.MeshVolumeViewportTest.setUp(self)
        self.publish = volume_fixture.MeshVolumeViewportTest.publish.__get__(self)
        self.commands = MeshCommands(self.owner)
        self.commands.run_mesh_task = lambda _, __, calculate: calculate(lambda: False)

    def inputs(self, both_owned):
        graph, component, _ = fixture()
        owner = graph.results[component.id].occurrence.identity
        moved, _ = move_rigid(graph, owner, RootRigidMotion((13., 4., 8.), (0, 0, 90.)))
        self.manager.install_parametric_graph(moved)
        self.browser.refresh(self.manager)
        frames = MeshComponentFrames(moved)
        target = attach_mesh_import(box_mesh(name='Target'), owner, frames)
        tool = (attach_mesh_import(box_mesh((0., 0., 0.), (1., 9., 10.), name='Divider'), owner, frames) if both_owned
                else box_mesh((13., 4., 8.), (9., 1., 10.), name='World divider'))
        self.publish(target, tool)
        return target, tool, moved

    def drive(self, action):
        phases = []
        scene = self.scene.meshes
        def step(dialog):
            phases.append(dialog.objectName())
            if dialog.objectName() == 'meshBooleanOptions':
                # Swap twice verifies role labels are independent and unique.
                initial = dialog.options()
                dialog.flip()
                self.assertEqual(dialog.options()[:2], initial[1::-1])
                dialog.flip()
                self.assertEqual(dialog.options()[:2], initial[:2])
                return QtWidgets.QDialog.Accepted
            actors = [actor for name, actor in self.plotter.actors.items() if name.startswith('mesh-boolean-preview-')]
            self.assertEqual(len(actors), 2)
            self.assertTrue(all(not actor.GetPickable() and not actor.GetUseBounds() for actor in actors))
            self.assertIs(self.scene.meshes, scene)
            if action == 'stale':
                self.owner.documents.current = object()
            return QtWidgets.QDialog.Rejected if action == 'cancel' else QtWidgets.QDialog.Accepted
        self.owner.exec_viewport_tool = step
        accepted = run_mesh_boolean(self.commands)
        self.assertEqual(phases, ['meshBooleanOptions', 'meshBooleanReview'])
        self.assertFalse(any(name.startswith('mesh-boolean-preview-') for name in self.plotter.actors))
        return accepted

    def test_same_owner_split_appends_two_owned_meshes_and_one_undo_unit(self):
        a, b, graph = self.inputs(True)
        self.assertTrue(self.drive('create'), self.owner.report_status.call_args)
        self.assertEqual(self.scene.meshes[:2], (a, b))
        result = self.scene.meshes[2:]
        self.assertEqual(len(result), 2)
        self.assertTrue(all(copy.attachment == a.attachment for copy in result))
        frames = MeshComponentFrames(graph)
        bounds = [project_mesh(copy, frames).geometry.points.mean(axis=0) for copy in result]
        self.assertLess(float(bounds[0][1]), 4.)
        self.assertGreater(float(bounds[1][1]), 4.)
        self.assertTrue(self.commands.undo_mesh())
        self.assertEqual(self.scene.meshes, (a, b))
        self.assertTrue(self.commands.redo_mesh())
        self.assertEqual(self.scene.meshes[2:], result)

    def test_mixed_owner_outputs_remain_root_and_cancel_or_stale_never_appends(self):
        target, tool, _ = self.inputs(False)
        self.assertFalse(self.drive('cancel'))
        self.assertFalse(self.drive('stale'))
        self.assertEqual(self.scene.meshes, (target, tool))
        self.assertTrue(self.drive('create'))
        self.assertTrue(all(copy.attachment is None for copy in self.scene.meshes[2:]))
        self.assertTrue(all(np.isfinite(copy.geometry.points).all() for copy in self.scene.meshes[2:]))
