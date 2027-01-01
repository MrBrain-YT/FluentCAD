"""STEP geometry, face picking and exact preview handoff on assemblies."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.extrude_dialog import ExtrudeDialog, body_scope_menu, chosen_body_faces
from UI.model import ModelConverter as converter
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.fusion_documents import decode_snapshot
from UI.model.project_insert import insert_step


class LargeStepTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    @staticmethod
    def stock():
        box = cad.Box(8, 6, 4)
        return cad.Compound([box, cad.Pos(20, 0, 0) * cad.Rot(20, 30, 0) * box])

    def test_scope_keeps_first_face_of_each_located_instance_without_rewalking_solids(self):
        part = self.stock()
        faces = list(part.faces())
        expected = [faces.index(body.faces()[0]) for body in part.solids()]
        notify = Mock()
        manager = SimpleNamespace(current_part=part, _pick_part=part, _body_faces=faces,
                                  operation_geometry_selection=lambda kind, index: (kind, index))
        with patch.object(cad.Solid, 'faces', side_effect=AssertionError('rescanned body')), \
                patch.object(part, 'faces', side_effect=AssertionError('rescanned assembly')):
            button = body_scope_menu(manager, notify)
        actions = button.menu().actions()
        self.assertEqual([action.data() for action in actions], expected)
        self.assertIsNone(chosen_body_faces(manager, button))
        actions[1].setChecked(True)
        self.assertEqual(chosen_body_faces(manager, button), [('face', expected[1])])
        notify.assert_called_once()
        button.deleteLater()

    def test_step_insert_keeps_existing_solids_and_one_undo_step(self):
        plot = pv.Plotter(off_screen=True)
        self.addCleanup(plot.close)
        manager = ActionManager(plot)
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'two.step'
            cad.export_step(self.stock(), path)
            with patch('UI.model.solid_operations.combine_solid', side_effect=AssertionError('double check')):
                insert_step(manager, str(path), 'First')
            self.assertEqual(len(manager.current_part.solids()), 2)
            self.assertEqual(manager.undo_stack, [None])
            old = manager.current_part
            cad.export_step(cad.Pos(45, 0, 0) * cad.Box(2, 2, 2), path)
            insert_step(manager, str(path), 'Second')
            self.assertEqual(len(manager.current_part.solids()), 3)
            self.assertIs(manager.undo_stack[-1], old)

    def test_step_from_team_keeps_frozen_feature_without_temporary_project(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'two.step'
            cad.export_step(self.stock(), path)
            with patch('UI.model.fusion_geometry.convert', side_effect=AssertionError('archive round trip')), \
                    patch('build123d.import_step', side_effect=AssertionError('linked XCAF sources')):
                state, _ = decode_snapshot(path.read_bytes(), '.step', Event())
            self.assertEqual(len(state), 13)
            self.assertEqual(state[8], 'mm')
            graph = state[5]
            self.assertIs(state[0], graph.latest_solid)
            self.assertEqual(len(graph.features), 1)
            self.assertEqual(graph.features[0].kind, 'frozen_body')
            self.assertEqual(len(FeatureGraph.from_data(graph.to_data()).latest_solid.solids()), 2)
            with self.assertRaises(ValueError):
                decode_snapshot(b'not a STEP document', '.stp', Event())

    def test_preview_retains_full_resolution_and_rejects_stale_geometry(self):
        changed = cad.Compound([cad.Box(2, 2, 2).translate((15, 0, 0)), cad.Cylinder(3, 5)])
        reused = converter.DisplayMesh(changed)
        full = converter.b123d_to_pro_mesh(changed, .001, .05, capture_parameters=True)
        self.assertEqual(reused.mesh.points.tobytes(), full.points.tobytes())
        self.assertEqual(reused.mesh.faces.tobytes(), full.faces.tobytes())
        for data in ('point_data', 'cell_data'):
            for key, array in getattr(full, data).items():
                np.testing.assert_array_equal(getattr(reused.mesh, data)[key], array)
        self.assertTrue(reused.matches(changed, .05))
        self.assertFalse(reused.matches(changed, .1))
        self.assertFalse(reused.matches(self.stock(), .05))
        reused.mesh.points = reused.mesh.points + [1., 0., 0.]
        self.assertFalse(reused.matches(changed, .05))

    def test_confirm_uses_only_the_matching_exact_preview(self):
        plot = pv.Plotter(off_screen=True)
        self.addCleanup(plot.close)
        manager = ActionManager(plot)
        shape = self.stock()
        prepared = converter.DisplayMesh(shape)
        with patch('UI.model.ActionManager.b123d_to_pro_mesh', side_effect=AssertionError('converted twice')):
            manager.commit_result(shape, prepared=prepared)
        self.assertIs(manager.current_part, shape)
        different = cad.Box(1, 2, 3)
        manager.commit_result(different, prepared=prepared)
        self.assertIs(manager.current_part, different)
        self.assertEqual(manager._canonical_body_mesh.n_cells, 12)

    def test_parametric_face_preview_is_one_editable_feature_and_one_undo(self):
        plot = pv.Plotter(off_screen=True)
        self.addCleanup(plot.close)
        manager = ActionManager(plot)
        graph = FeatureGraph([Feature.create('Stock', 'frozen_body', {'brep': encode_body(self.stock())})])
        with patch('UI.model.ActionManager.DENSE_CELLS', 1):
            manager.install_parametric_graph(graph, reset_history=True)
        top = next(i for i, face in enumerate(manager.current_part.faces()) if face.normal_at().Z > .9999)
        manager.selected_face_ids, manager.selected_face_id = {top}, top
        manager.prepare_selected_face_profile()
        with patch('UI.main.extrude_dialog.ExtrudeHandle'):
            dialog = ExtrudeDialog(manager, manager.extrusion_profile_indices())
            self.addCleanup(dialog.deleteLater)
            self.assertEqual(dialog.distance.value(), 0.)
            self.assertIsNone(dialog.result_shape)
            dialog.distance.setValue(1.)
            dialog.flush_preview()
            self.assertIsNotNone(dialog.result_shape, dialog.message.text())
            self.assertIs(manager.parametric_graph, graph)
            self.assertIs(dialog.reviewed_extrusion[1].latest_solid, dialog.result_shape)
            with patch.object(manager, 'commit_parametric_extrusion', side_effect=AssertionError('second Boolean')):
                dialog.commit_extrusion()
        self.assertEqual(len(manager.graph_undo), 1)
        committed = manager.parametric_graph
        self.assertEqual([step.kind for step in committed.features], ['frozen_body', 'extrude'])
        self.assertAlmostEqual(committed.latest_solid.volume, graph.latest_solid.volume + 8. * 6.)
        reopened = FeatureGraph.from_data(committed.to_data())
        self.assertAlmostEqual(reopened.latest_solid.volume, committed.latest_solid.volume)

    def test_only_unchanged_placed_bodies_reuse_their_exact_display_triangles(self):
        fixed = cad.Cylinder(3., 5.)
        moved = cad.Pos(18., 3., 0.) * fixed
        first = cad.Compound([fixed, moved])
        original = converter.DisplayMesh(first)
        changed = cad.Compound([cad.Box(2, 2, 2).translate((15, 0, 0)), fixed])
        with patch.object(converter, '_face_arrays', wraps=converter._face_arrays) as read:
            result = converter.DisplayMesh(changed, (first, original.mesh))
        self.assertEqual(read.call_count, 6)
        full = converter.b123d_to_pro_mesh(changed, .001, .05, capture_parameters=True)
        for field in ('points', 'faces'):
            np.testing.assert_array_equal(getattr(result.mesh, field), getattr(full, field))
        for data in ('point_data', 'cell_data'):
            for key, array in getattr(full, data).items():
                np.testing.assert_array_equal(getattr(result.mesh, data)[key], array)
        invalid = original.mesh.copy()
        del invalid.point_data[converter.CAD_NODE]
        with patch.object(converter, '_face_arrays', wraps=converter._face_arrays) as read:
            converter.DisplayMesh(changed, (first, invalid))
        self.assertEqual(read.call_count, len(changed.faces()))
