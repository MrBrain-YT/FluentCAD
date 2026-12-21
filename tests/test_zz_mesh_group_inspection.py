from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.mesh_group_inspection_dialog import MeshGroupInspectionDialog
from UI.main.mesh_ribbon import create_mesh_tab
from UI.main.mesh_scene import MeshScene, MeshSceneUpdateError
from UI.model.ActionManager import ActionManager
from UI.model.document_mesh import MeshBody, TriangleGeometry
from test_parts_list import host_viewport_forms
from test_sketch_scene_constraints import dispose_viewport_test_widget
from UI.model.mesh_group_inspection import INTERFACE, NONMANIFOLD, OPEN, WINDING, inspect_face_groups


def body(points, faces, groups):
    geometry = TriangleGeometry(np.asarray(points, dtype='<f8').tobytes(),
                                np.asarray(faces, dtype='<u4').tobytes())
    return MeshBody('a' * 32, 'Plate', geometry, face_groups=np.asarray(groups, dtype='<u4').tobytes())


def plate(groups=(0, 1)):
    return body(((0, 0, 0), (30, 0, 0), (30, 40, 0), (0, 40, 0)),
                ((0, 1, 2), (0, 2, 3)), groups)


class GroupInspectionKernelTest(unittest.TestCase):
    def test_open_and_shared_edges_count_once_per_group(self):
        report = inspect_face_groups(plate())
        np.testing.assert_array_equal(report.triangle_count, [1, 1])
        np.testing.assert_array_equal(report.area, [600, 600])
        np.testing.assert_array_equal(report.open_length, [70, 70])
        np.testing.assert_array_equal(report.shared_length, [50, 50])
        self.assertEqual(sorted(report.outline(0)[1]), [OPEN, OPEN, INTERFACE])
        edges, flags = report.outline(1)
        np.testing.assert_array_equal(edges[flags == INTERFACE], [[0, 2]])
        self.assertFalse(edges.flags.writeable)

    def test_same_label_not_boundary_and_closed_group_has_no_outline(self):
        report = inspect_face_groups(plate((0, 0)))
        self.assertEqual(report.area[0], 1200)
        self.assertEqual(report.open_length[0], 140)
        self.assertEqual(report.shared_length[0], 0)
        self.assertEqual(len(report.outline(0)[0]), 4)
        tetra = body(((0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)),
                     ((0, 2, 1), (0, 1, 3), (1, 2, 3), (2, 0, 3)), (0, 0, 0, 0))
        closed = inspect_face_groups(tetra)
        self.assertEqual(len(closed.outline(0)[0]), 0)
        self.assertEqual(closed.open_length[0], 0)
        self.assertEqual(closed.winding_edges[0], 0)

    def test_nonmanifold_count_and_winding_are_not_conflated(self):
        p = ((0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1), (0, -1, 0))
        three = inspect_face_groups(body(p, ((0, 1, 2), (1, 0, 3), (0, 1, 4)), (0, 0, 1)))
        np.testing.assert_array_equal(three.nonmanifold_edges, [1, 1])
        np.testing.assert_array_equal(three.winding_edges, [0, 0])
        np.testing.assert_array_equal(three.shared_length, [1, 1])
        self.assertIn(INTERFACE | NONMANIFOLD, three.outline(0)[1])
        oriented_wrong = inspect_face_groups(body(p, ((0, 1, 2), (0, 1, 4)), (0, 0)))
        np.testing.assert_array_equal(oriented_wrong.winding_edges, [1])
        self.assertEqual(oriented_wrong.shared_length[0], 0)
        self.assertIn(WINDING, oriented_wrong.outline(0)[1])

    def test_coincident_coordinates_do_not_weld(self):
        a = ((0, 0, 0), (30, 0, 0), (30, 40, 0))
        report = inspect_face_groups(body(a + a, ((0, 1, 2), (3, 4, 5)), (0, 1)))
        np.testing.assert_array_equal(report.shared_length, [0, 0])
        np.testing.assert_array_equal(report.open_length, [120, 120])

    def test_outline_bound_does_not_hide_table_data(self):
        with patch('UI.model.mesh_group_inspection.MAX_OUTLINE_EDGES', 2):
            report = inspect_face_groups(plate())
            self.assertIsNone(report.outline(0))
            self.assertEqual(report.open_length[0], 70)
        self.assertRaises(ValueError, report.outline, -1)
        self.assertRaises(ValueError, inspect_face_groups, plate(()))
        with patch('UI.model.mesh_group_inspection.MAX_INSPECTION_TRIANGLES', 1):
            self.assertRaises(ValueError, inspect_face_groups, plate())

    def test_against_independent_reference_with_random_triangle_labels_and_winding(self):
        gen = np.random.default_rng(9042)
        points = gen.normal(size=(20, 3))
        faces = [gen.choice(len(points), 3, replace=False) for _ in range(150)]
        labels = gen.integers(0, 8, len(faces))
        mesh = body(points, faces, labels)
        report = inspect_face_groups(mesh)
        refs = defaultdict(list)
        for (a, b, c), label in zip(faces, labels, strict=True):
            for first, second in ((a, b), (b, c), (c, a)):
                refs[tuple(sorted((first, second)))].append((label, first < second))
        for group in range(8):
            expected, open_length, shared_length = {}, 0., 0.
            for edge, members in refs.items():
                involved = {label for label, _ in members}
                if group not in involved:
                    continue
                length = np.linalg.norm(points[edge[0]] - points[edge[1]])
                flag = 0
                if len(members) == 1:
                    flag |= OPEN
                    open_length += length
                if len(involved) > 1:
                    flag |= INTERFACE
                    shared_length += length
                if len(members) > 2:
                    flag |= NONMANIFOLD
                if len(members) == 2 and members[0][1] == members[1][1]:
                    flag |= WINDING
                if flag:
                    expected[edge] = flag
            edges, flags = report.outline(group)
            self.assertEqual(dict(zip(map(tuple, edges), flags.tolist(), strict=True)), expected)
            self.assertAlmostEqual(report.open_length[group], open_length)
            self.assertAlmostEqual(report.shared_length[group], shared_length)
            self.assertEqual(report.nonmanifold_edges[group], sum(bool(x & NONMANIFOLD) for x in expected.values()))
            self.assertEqual(report.winding_edges[group], sum(bool(x & WINDING) for x in expected.values()))


class GroupInspectionViewportTest(unittest.TestCase):
    def setUp(self):
        self.plotter = pv.Plotter(off_screen=True, window_size=(480, 320))
        self.addCleanup(self.plotter.close)
        self.scene = MeshScene(self.plotter)
        self.mesh = plate()
        self.scene.install((self.mesh,))
        self.actor = self.scene.actors[self.mesh.identity]
        self.mapper = self.actor.GetMapper()

    def test_toggle_neither_replaces_actors_nor_changes_mesh_visibility_and_picking(self):
        saved = self.scene.meshes
        self.assertTrue(self.mapper.GetScalarVisibility())
        self.assertTrue(self.scene.set_face_group_display(False))
        self.assertFalse(self.scene.set_face_group_display(False))
        self.assertIs(self.scene.meshes, saved)
        self.assertIs(self.actor, self.scene.actors[self.mesh.identity])
        self.assertTrue(self.actor.GetVisibility())
        self.assertFalse(self.actor.GetPickable())
        self.assertFalse(self.mapper.GetScalarVisibility())
        self.scene.preview_face_groups(self.mesh.identity, (0,))
        self.assertTrue(self.mapper.GetScalarVisibility())
        self.scene.preview_face_groups(self.mesh.identity, ())
        self.assertFalse(self.mapper.GetScalarVisibility())
        self.scene.install((replace(self.mesh, face_groups=plate((0, 0)).face_groups),))
        self.assertFalse(self.scene.actors[self.mesh.identity].GetMapper().GetScalarVisibility())
        self.assertTrue(self.scene.set_face_group_display(True))
        self.assertTrue(self.scene.actors[self.mesh.identity].GetMapper().GetScalarVisibility())

    def test_render_failure_restores_mapper_and_baseline(self):
        with patch.object(self.plotter, 'render', side_effect=RuntimeError('test failure')):
            self.assertRaises(MeshSceneUpdateError, self.scene.set_face_group_display, False)
        self.assertTrue(self.scene.show_face_groups)
        self.assertTrue(self.mapper.GetScalarVisibility())

    def test_outline_not_pickable_not_in_bounds_and_removed_by_handle(self):
        props = tuple(self.plotter.renderer.GetViewProps())
        self.scene.show_group_outline(self.mesh, inspect_face_groups(self.mesh).outline(0))
        self.assertEqual(len(self.scene._group_outline_actors), 2)
        for actor in self.scene._group_outline_actors:
            self.assertFalse(actor.GetPickable())
            self.assertFalse(actor.GetUseBounds())
        self.scene.clear_group_outline()
        self.assertEqual(tuple(self.plotter.renderer.GetViewProps()), props)
        self.assertFalse(self.scene._group_outline_actors)

    def test_outline_attach_failure_does_not_orphan_lines(self):
        props = tuple(self.plotter.renderer.GetViewProps())
        original = self.plotter.add_actor

        def add(*args, **kwargs):
            original(*args, **kwargs)
            raise RuntimeError('hook failed after attachment')

        with patch.object(self.plotter, 'add_actor', side_effect=add):
            self.assertRaises(RuntimeError, self.scene.show_group_outline,
                              self.mesh, inspect_face_groups(self.mesh).outline(0))
        self.assertEqual(tuple(self.plotter.renderer.GetViewProps()), props)


class GroupInspectionDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_sorted_selection_and_viewport_pick_use_source_ids(self):
        picked, highlighted = [1], []
        dialog = MeshGroupInspectionDialog(None, '<Plate>', inspect_face_groups(plate()), 'cm', str,
                                           pick=lambda: picked[0],
                                           preview=lambda index, outline: highlighted.append(index))
        self.addCleanup(dialog.close)
        dialog.table.sortByColumn(0, QtCore.Qt.DescendingOrder)
        dialog.table.selectRow(0)
        self.assertEqual(highlighted[-1], 1)
        picked[0] = 0
        dialog.scene_click()
        self.assertEqual(highlighted[-1], 0)
        dialog.reset.click()
        self.assertIsNone(highlighted[-1])
        self.assertEqual(dialog.model.data(dialog.model.index(0, 2), dialog.model.VALUE), 6.)
        self.assertEqual(dialog.model.data(dialog.model.index(0, 3), dialog.model.VALUE), 7.)

    def hosted_owner(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        owner.plotter = pv.Plotter(off_screen=True, window_size=(480, 320))
        self.addCleanup(owner.plotter.close)
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        host_viewport_forms(owner)
        owner.action_manager = ActionManager(owner.plotter)
        owner.tool_tabs = QtWidgets.QTabWidget(owner.window)
        owner.command_actions = {}
        owner.mesh_scene = MeshScene(owner.plotter)
        owner.report_status = Mock()
        owner.update_tool_state = Mock()
        owner.documents = SimpleNamespace(current=object())
        ribbon = create_mesh_tab(owner)
        self.addCleanup(dispose_viewport_test_widget, ribbon)
        return owner

    def test_real_host_restores_baseline_and_does_not_add_document_history(self):
        owner = self.hosted_owner()
        original = owner.mesh_scene
        mesh = plate()
        original.install((mesh,))
        saved = original.meshes
        owner.model_browser.set_mesh_rows(saved)
        owner.mesh_commands.refresh_availability()
        owner.command_actions['mesh_display_groups'].trigger()
        self.assertFalse(original.show_face_groups)
        owner.command_actions['mesh_inspect_groups'].trigger()
        dialog = owner.active_operation_dialog
        self.assertIsInstance(dialog, MeshGroupInspectionDialog)
        try:
            self.assertTrue(owner.action_manager.interaction_locked)
            self.assertFalse(dialog.isWindow())
            self.assertTrue(dialog.property('anchorUnderCube'))
            dialog.table.selectRow(0)
            self.assertTrue(original._group_outline_actors)
            self.assertTrue(original.actors[mesh.identity].GetMapper().GetScalarVisibility())
            with TemporaryDirectory() as directory:
                report = Path(directory) / 'audit.csv'
                self.assertTrue(dialog.export_to(report))
                self.assertIn('1,1,600,70,50,0,0', report.read_text())
                owner.documents.current = object()
                self.assertFalse(dialog.export_to(Path(directory) / 'stale.csv'))
                self.assertFalse((Path(directory) / 'stale.csv').exists())
        finally:
            dialog.reject()
        self.assertFalse(original._group_outline_actors)
        self.assertFalse(original.actors[mesh.identity].GetMapper().GetScalarVisibility())
        self.assertIs(original.meshes, saved)
        self.assertIsNone(owner.action_manager.parametric_graph)
        self.assertFalse(owner.action_manager.interaction_locked)

    def test_fault_filter_does_not_renumber_groups_or_change_csv(self):
        mesh = body(((0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1), (0, -1, 0),
                     (3, 3, 3), (3, 4, 3), (4, 3, 3)),
                    ((0, 1, 2), (0, 1, 3), (5, 6, 7)), (1, 1, 0))
        with TemporaryDirectory() as directory:
            target = Path(directory) / 'result.csv'
            owner = SimpleNamespace(window=None)
            dialog = MeshGroupInspectionDialog(None, 'Check', inspect_face_groups(mesh), 'cm', str,
                                               pick=lambda: 1, preview=lambda *_: True,
                                               owner=owner, current=lambda: True)
            self.addCleanup(dispose_viewport_test_widget, dialog)
            dialog.faults_only.setChecked(True)
            self.assertEqual(dialog.sorted.rowCount(), 1)
            self.assertEqual(dialog.sorted.mapToSource(dialog.sorted.index(0, 0)).row(), 1)
            self.assertTrue(dialog.export_to(target))
            csv = target.read_text()
            self.assertTrue(csv.startswith('group,triangles,area_cm2,'))
            self.assertEqual([line.split(',')[:2] for line in csv.splitlines()[1:]], [['1', '1'], ['2', '2']])
            with patch('UI.main.mesh_group_inspection_dialog.review_export_targets', return_value=None):
                self.assertFalse(dialog.export_to(target))
            self.assertEqual(target.read_text(), csv)


    def test_create_planar_ring_in_host_and_undo_as_one_edit(self):
        owner = self.hosted_owner()
        source = square_ring()
        scene = owner.mesh_scene
        scene.install((source,))
        owner.model_browser.set_mesh_rows(scene.meshes)
        owner.mesh_commands.refresh_availability()
        owner.command_actions['mesh_inspect_groups'].trigger()
        dialog = owner.active_operation_dialog
        dialog.table.selectRow(0)
        self.assertTrue(dialog.sketch_button.isEnabled())
        dialog.sketch_button.click()
        self.assertIsNone(owner.active_operation_dialog)
        self.assertEqual(len(owner.action_manager.graph_undo), 1)
        graph = owner.action_manager.parametric_graph
        result = graph.results[graph.features[-1].id]
        np.testing.assert_allclose(sorted(face.area for face in result.profiles), [16., 48.])
        self.assertIs(scene.find(source.identity), source)
        owner.action_manager.undo_solid()
        self.assertFalse(owner.action_manager.parametric_graph.features)
        self.assertIs(scene.find(source.identity), source)

    def test_reject_nonplanar_group_keeps_table_and_mesh_unchanged(self):
        owner = self.hosted_owner()
        source = body(((0, 0, 0), (1, 0, 0), (0, 1, .1), (1, 1, 0)),
                      ((0, 1, 2), (1, 3, 2)), (0, 0))
        owner.mesh_scene.install((source,))
        owner.model_browser.set_mesh_rows(owner.mesh_scene.meshes)
        owner.mesh_commands.refresh_availability()
        owner.command_actions['mesh_inspect_groups'].trigger()
        dialog = owner.active_operation_dialog
        try:
            dialog.table.selectRow(0)
            dialog.sketch_button.click()
            self.assertIs(owner.active_operation_dialog, dialog)
            self.assertIn('planar', dialog.legend.text())
            self.assertIsNone(owner.action_manager.parametric_graph)
        finally:
            dialog.reject()


def square_ring(transform=lambda points: points):
    points = np.array(((-4, -4, 0), (4, -4, 0), (4, 4, 0), (-4, 4, 0),
                       (-2, -2, 0), (2, -2, 0), (2, 2, 0), (-2, 2, 0)), dtype=float)
    faces = [(a, (a + 1) % 4, (a + 1) % 4 + 4) for a in range(4)]
    faces.extend((a, (a + 1) % 4 + 4, a + 4) for a in range(4))
    return body(transform(points), faces, [0] * len(faces))


class GroupSketchKernelTest(unittest.TestCase):
    def test_tilted_ring_preserves_material_and_hole_regions_and_archive(self):
        from UI.model.feature_graph import FeatureGraph
        from UI.model.mesh_group_profiles import planar_group_profile, prepare_planar_group_sketch

        def tilt(points):
            return points @ np.array(((.6, 0, .8), (0, 1, 0), (-.8, 0, .6))) + (4, -7, 3)

        mesh = square_ring(tilt)
        report = inspect_face_groups(mesh)
        profile = planar_group_profile(mesh, report, 0)
        self.assertEqual(len(profile.loops), 2)
        self.assertAlmostEqual(profile.material_area, 48.)
        np.testing.assert_allclose(profile.regions, [16., 48.])
        candidate, sketch_id, initial_undo = prepare_planar_group_sketch(
            None, mesh, report, 0, 'Planar ring', 'Mesh group plane')
        self.assertFalse(initial_undo.features)
        rebuilt = FeatureGraph.from_data(candidate.to_data())
        self.assertEqual(len(rebuilt.features), 2)
        self.assertEqual(len(rebuilt.features[-1].parameters['entities']), 8)
        np.testing.assert_allclose(sorted(face.area for face in rebuilt.results[sketch_id].profiles), [16., 48.])

    def test_one_group_of_two_uses_interface_as_boundary_without_neighbor(self):
        from UI.model.mesh_group_profiles import prepare_planar_group_sketch

        mesh = plate()
        report = inspect_face_groups(mesh)
        candidate, identity, _ = prepare_planar_group_sketch(None, mesh, report, 1, 'Triangle', 'Group plane')
        profile, = candidate.results[identity].profiles
        self.assertAlmostEqual(profile.area, 600.)

    def test_warped_group_and_branching_group_are_not_flattened(self):
        from UI.model.mesh_group_profiles import planar_group_profile

        warped = body(((0, 0, 0), (1, 0, 0), (0, 1, .1), (1, 1, 0)),
                      ((0, 1, 2), (1, 3, 2)), (0, 0))
        with self.assertRaisesRegex(ValueError, 'planar'):
            planar_group_profile(warped, inspect_face_groups(warped), 0)
        branching = body(((0, 0, 0), (1, 0, 0), (0, 1, 0), (-1, 0, 0), (0, -1, 0)),
                         ((0, 1, 2), (0, 3, 4)), (0, 0))
        with self.assertRaisesRegex(ValueError, 'branch'):
            planar_group_profile(branching, inspect_face_groups(branching), 0)

    def test_distinct_indexed_but_intersecting_islands_refused(self):
        from UI.model.mesh_group_profiles import planar_group_profile

        mesh = body(((0, 0, 0), (4, 0, 0), (2, 4, 0), (0, 3, 0), (2, -1, 0), (4, 3, 0)),
                    ((0, 1, 2), (3, 4, 5)), (0, 0))
        with self.assertRaisesRegex(ValueError, 'overlap'):
            planar_group_profile(mesh, inspect_face_groups(mesh), 0)
