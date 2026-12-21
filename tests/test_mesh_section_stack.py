"""A section stack reviews real contour stations and creates one editable edit."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import build123d as cad
import ezdxf
import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.main.mesh_ribbon import MeshCommands
from UI.main.mesh_sections_dialog import run_mesh_section_stack
from UI.model.component_rigid_motion import RootRigidMotion
from UI.model.document_mesh_cut import DatumCutFrame
from UI.model.document_mesh_sections import (
    SectionStackPlan, build_mesh_section_stack, create_section_stack_features, station_world_paths, write_mesh_section_dxf,
)
from UI.model.feature_graph import FeatureGraph
from UI.model.mesh_component_document import MeshComponentFrames, attach_mesh_import, project_mesh
from test_component_placement import fixture
from test_document_mesh_boolean import box_mesh
from test_mesh_component_document import move_rigid
import test_mesh_volume_selection as volume_fixture


class MeshSectionStackTest(unittest.TestCase):
    def test_exact_profiles_across_world_slices_and_unavailable_ends(self):
        mesh = box_mesh()
        report = build_mesh_section_stack(mesh, SectionStackPlan('XY', -4., 1., 9))
        usable = [station for station in report.stations if station.available]
        self.assertEqual(len(usable), 5)
        self.assertEqual([station.position for station in usable], [-2., -1., 0., 1., 2.])
        self.assertEqual(usable[0].closed_contours, 1)
        self.assertEqual(usable[0].open_contours, 0)
        self.assertEqual(usable[0].segments, 4)
        self.assertAlmostEqual(usable[0].length_mm, 18.)
        self.assertIn('mesh face', report.stations[1].issue)
        self.assertIn('intersects', report.stations[0].issue)
        actual = station_world_paths(report, usable[0])[0]
        np.testing.assert_array_equal(actual[:, 2], -2.)
        np.testing.assert_allclose(np.ptp(actual[:, :2], axis=0), (4., 5.))

    def test_saved_local_plane_controls_stack_normal_and_closure_is_not_duplicated(self):
        pose = cad.Pos(70., 32., -4.) * cad.Rot(0., 0., 31.)
        graph, component, _ = fixture()
        owner = graph.results[component.id].occurrence.identity
        moved, _ = move_rigid(graph, owner, RootRigidMotion((70., 32., -4.), (0, 0, 31.)))
        frames = MeshComponentFrames(moved)
        authored = attach_mesh_import(box_mesh(), owner, frames)
        mesh = project_mesh(authored, frames).world_edit_input()
        frame = DatumCutFrame(tuple(pose.position), tuple(pose.x_axis.direction), tuple(pose.z_axis.direction))
        report = build_mesh_section_stack(mesh, SectionStackPlan(frame, 2., -1., 5))
        self.assertEqual([row.position for row in report.stations], [2., 1., 0., -1., -2.])
        self.assertTrue(all(row.available for row in report.stations))
        datum, sketch = create_section_stack_features(report, (3,), mesh)
        self.assertEqual(len(sketch.parameters['points']), 4)
        self.assertEqual(len(sketch.parameters['entities']), 4)
        self.assertTrue(all(not row['construction'] for row in sketch.parameters['entities']))
        rebuilt = FeatureGraph([datum, sketch])
        self.assertAlmostEqual(rebuilt.results[sketch.id].profiles[0].area, 20., places=6)
        np.testing.assert_allclose(tuple(rebuilt.results[datum.id].origin), (70., 32., -5.))

    def test_dxf_records_separate_world_layers_and_stages_replacements(self):
        mesh = box_mesh()
        report = build_mesh_section_stack(mesh, SectionStackPlan('YZ', -1., 1., 3))
        with TemporaryDirectory() as folder:
            target = Path(folder) / 'stack.dxf'
            self.assertEqual(write_mesh_section_dxf(target, report, (0, 2)), target)
            existing = target.read_bytes()
            drawing = ezdxf.readfile(target)
            self.assertEqual(drawing.header['$INSUNITS'], 4)
            self.assertEqual({entity.dxf.layer for entity in drawing.modelspace()}, {'SECTION_001', 'SECTION_003'})
            for polyline in drawing.modelspace():
                self.assertTrue(polyline.is_closed)
                self.assertEqual(len(polyline.vertices), 4)
                position = -1. if polyline.dxf.layer.endswith('001') else 1.
                self.assertTrue(all(vertex.dxf.location.x == position for vertex in polyline.vertices))
            def stale():
                raise ValueError('destination changed')
            with self.assertRaisesRegex(ValueError, 'destination changed'):
                write_mesh_section_dxf(target, report, (1,), before_replace=stale)
            self.assertEqual(target.read_bytes(), existing)

    def test_invalid_budget_empty_contours_and_cancelled_requests_are_refused(self):
        mesh = box_mesh()
        with self.assertRaisesRegex(ValueError, 'nonzero'):
            SectionStackPlan('XY', 0., 0., 6)
        with patch('UI.model.document_mesh_sections.MAX_SECTION_WORK', 14):
            with self.assertRaisesRegex(ValueError, 'budget'):
                build_mesh_section_stack(mesh, SectionStackPlan('XY', 0., 1., 2))
        blank = build_mesh_section_stack(mesh, SectionStackPlan('XY', 20., 1., 2))
        with self.assertRaisesRegex(ValueError, 'valid contours'):
            create_section_stack_features(blank, (0,), mesh)
        self.assertIsNone(build_mesh_section_stack(mesh, blank.plan, cancelled=lambda: True))


class MeshSectionStackViewportTest(unittest.TestCase):
    def setUp(self):
        volume_fixture.MeshVolumeViewportTest.setUpClass()
        volume_fixture.MeshVolumeViewportTest.setUp(self)
        self.publish = volume_fixture.MeshVolumeViewportTest.publish.__get__(self)
        self.commands = MeshCommands(self.owner)
        self.commands.run_mesh_task = lambda _, __, calculate: calculate(lambda: False)

    def test_three_previews_two_editable_profiles_one_undo_and_dxf(self):
        source = box_mesh()
        self.publish(source)
        before = self.scene.meshes
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'stack.dxf'
            def drive(dialog):
                if dialog.objectName() == 'meshSectionStackOptions':
                    dialog.count.setValue(3)
                    dialog.fit()
                    return QtWidgets.QDialog.Accepted
                self.assertEqual(dialog.objectName(), 'meshSectionStackReview')
                dialogs = [actor for name, actor in self.plotter.actors.items() if name.startswith('mesh-section-stack-')]
                self.assertEqual(len(dialogs), 3)
                self.assertTrue(all(not actor.GetPickable() and not actor.GetUseBounds() for actor in dialogs))
                dialog.table.topLevelItem(1).setCheckState(0, QtCore.Qt.Unchecked)
                self.assertEqual(dialog.choices(), (0, 2))
                dialog.save_dxf()
                self.assertIn('Saved section stack', dialog.notice.text())
                return QtWidgets.QDialog.Accepted
            self.owner.exec_viewport_tool = drive
            with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(path), '')):
                self.assertTrue(run_mesh_section_stack(self.commands), self.owner.report_status.call_args)
            self.assertEqual(len(ezdxf.readfile(path).modelspace()), 2)
        graph = self.manager.parametric_graph
        self.assertEqual([step.kind for step in graph.features], ['datum_plane', 'planar_sketch'] * 2)
        self.assertTrue(all(len(graph.results[step.id].profiles) == 1 for step in graph.features if step.kind == 'planar_sketch'))
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.features, ())
        self.assertFalse(any(name.startswith('mesh-section-stack-') for name in self.plotter.actors))
        self.assertIs(self.scene.meshes, before)

    def test_tab_switch_during_review_leaves_mesh_and_graph_intact(self):
        self.publish(box_mesh())
        before = self.scene.meshes
        def switch(dialog):
            if dialog.objectName() == 'meshSectionStackReview':
                self.owner.documents.current = object()
            return QtWidgets.QDialog.Accepted
        self.owner.exec_viewport_tool = switch
        self.assertFalse(run_mesh_section_stack(self.commands))
        self.assertIsNone(self.manager.parametric_graph)
        self.assertIs(self.scene.meshes, before)
        self.assertFalse(any(name.startswith('mesh-section-stack-') for name in self.plotter.actors))
