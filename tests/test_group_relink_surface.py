"""Review an exact surface-projection repair together with a planar reference."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.shell_language import ShellLanguage
from UI.model.feature_graph import Feature
from UI.model.project_to_surface import make_surface_projection, named_surface_projection_lines
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot

import test_independent_sketch_projection as projection_fixture
import test_sketch_scene_constraints as scene_fixture
import test_surface_projection_multiple_sources as surface_fixture


def design():
    graph, old, support, receiver = surface_fixture.design()
    replacement = Feature.create('Новый исходный эскиз', 'planar_sketch', {
        'points': {'a': [-12., 2.5], 'b': [12., 2.5], 'c': [-12., 6.5], 'd': [12., 6.5]},
        'entities': [{'type': 'line', 'points': keys} for keys in (['a', 'b'], ['c', 'd'])],
    }, old.input_id)
    new_support = Feature.create('Новая опорная грань', support.kind, support.parameters, support.input_id)
    index = next(i for i, item in enumerate(graph.features) if item.id == receiver.id)
    graph = graph.inserting(index, [replacement, new_support])
    named = named_surface_projection_lines(graph.results[old.id])
    segment, _ = make_surface_projection(old.id, graph.results[old.id], named[0][0], support.id,
                                        graph.results[support.id], 0, None, None, closest=True, link_id='on-face')
    planar, _ = make_sketch_link('project', 'sketch_curve', old.id, graph.results[old.id],
                                1, None, graph.results[receiver.id].plane, link_id='planar')
    graph.edit(receiver.id, parameters={'entities': [], 'links': [segment, planar]})
    return graph.without_features([old, support]), receiver, replacement, new_support, segment


def repair(graph, receiver, source, support, *, second_curve=False):
    shape = graph.results[source.id]
    key = named_surface_projection_lines(shape)[int(second_curve)][0]
    replacement, geometry = make_surface_projection(source.id, shape, key, support.id, graph.results[support.id],
                                                    0, None, None, closest=True, link_id='on-face')
    planar, projected = make_sketch_link('project', 'sketch_curve', source.id, shape, 1, None,
                                        graph.results[receiver.id].plane, link_id='planar')
    return ('on-face', replacement, geometry), ('planar', planar, projected)


class SurfaceGroupRelinkModelTest(unittest.TestCase):
    def test_mixed_native_repairs_keep_mode_trim_roles_and_associative_new_support(self):
        graph, receiver, source, support, original = design()
        before = graph.to_data()
        self.assertTrue(all(row.can_group_relink for row in lost_projections(graph, receiver.id)))
        candidate = relink_lost_projections(graph, receiver.id, repair(graph, receiver, source, support))
        self.assertEqual(graph.to_data(), before)
        self.assertFalse(lost_projections(candidate, receiver.id))
        face, planar = candidate.feature_step(receiver.id).parameters['links']
        for key in ('id', 'direction_mode', 'section_roles', 'section_topology'):
            self.assertEqual(face[key], original[key])
        self.assertEqual(face['target_face']['feature_id'], support.id)
        self.assertEqual(face['source_id'], source.id)
        self.assertEqual(planar['source_id'], source.id)
        shapes = dict(candidate.results[receiver.id].linked_edges)
        self.assertEqual([e.geom_type for key, e in shapes.items() if key.startswith('on-face:')].count(cad.GeomType.ELLIPSE), 2)
        self.assertAlmostEqual(shapes['planar:link'].position_at(.5).Y, 6.5)
        with TemporaryDirectory() as folder:
            save_snapshot(file := Path(folder, 'Group surface repair.fcad'), None, [], [], feature_graph=candidate)
            reopened = load_snapshot(file, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), candidate.to_data())
        updated = reopened.feature_step(source.id).parameters
        updated['points']['c'][1] = updated['points']['d'][1] = 7.5
        reopened.edit(source.id, parameters=updated)
        self.assertAlmostEqual(dict(reopened.results[receiver.id].linked_edges)['planar:link'].position_at(.5).Y, 7.5)
        self.assertFalse(lost_projections(reopened, receiver.id))

    def test_an_incompatible_native_path_does_not_relink_the_other_lost_curve(self):
        graph, receiver, source, support, _ = design()
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'topology|original'):
            relink_lost_projections(graph, receiver.id, repair(graph, receiver, source, support, second_curve=True))
        self.assertEqual(graph.to_data(), before)
        self.assertEqual({row.identifier for row in lost_projections(graph, receiver.id)}, {'on-face', 'planar'})


class SurfaceGroupRelinkViewportTest(unittest.TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.graph, self.receiver, self.source, self.support, _ = design()
        self.manager, _ = scene_fixture.SketchSceneConstraintsTest.viewport(self, self.receiver, self.graph)
        self.manager.plotter.camera.parallel_scale = 12.
        self.owner = projection_fixture.IndependentSketchProjectionTest.owner(self, self.manager)
        self.owner.plotter = self.owner.window
        self.owner.shell_language = ShellLanguage(self.owner)
        self.owner.shell_language.locale = 'Russian'
        self.owner.report_status = self.manager.status_callback = lambda _: None
        self.addCleanup(self.manager.stop_sketch_modifier)

    def scene_click(self, x, y, z):
        plotter = self.manager.plotter
        plotter.renderer.SetWorldPoint(x, y, z, 1.)
        plotter.renderer.WorldToDisplay()
        px, py, _ = plotter.renderer.GetDisplayPoint()
        plotter.iren.interactor.SetEventPosition(round(px), round(py))
        self.manager._on_hover()
        self.manager._on_click()

    def open(self):
        def run(dialog):
            def choose():
                try:
                    dialog.table.selectAll()
                    QtTest.QTest.mouseClick(dialog.relink_group, QtCore.Qt.LeftButton)
                finally:
                    if dialog.result() != QtWidgets.QDialog.Accepted:
                        dialog.reject()
            QtCore.QTimer.singleShot(0, choose)
            return dialog.exec()
        self.owner.panel_inputs = SimpleNamespace(exec_dialog=run)
        self.assertTrue(self.owner.manage_lost_projections())
        return self.owner.sketch_modifier_panel

    def test_native_two_stage_surface_pick_then_planar_pick_and_one_undo(self):
        panel = self.open()
        before = self.graph.to_data()
        self.assertEqual(panel.target.currentData(), self.support.id)
        self.assertTrue(panel.form.isRowVisible(panel.target))
        panel.source.setCurrentIndex(panel.source.findData(self.source.id))
        QtTest.QTest.mouseClick(panel.choose, QtCore.Qt.LeftButton)
        self.scene_click(0., 6.5, 5.)
        self.scene_click(0., 0., 0.)
        self.assertNotIn('on-face', panel.session.pending)
        self.assertFalse(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.cancel_pick, QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.choose, QtCore.Qt.LeftButton)
        self.scene_click(0., 2.5, 5.)
        self.assertNotIn('on-face', panel.session.pending)
        self.scene_click(0., 0., 0.)
        self.assertEqual(panel.records.topLevelItem(0).text(1), 'Подготовлено: Новый исходный эскиз → Новая опорная грань')
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        panel.records.setCurrentItem(panel.records.topLevelItem(1))
        self.assertFalse(panel.form.isRowVisible(panel.target))
        panel.source.setCurrentIndex(panel.source.findData(self.source.id))
        QtTest.QTest.mouseClick(panel.choose, QtCore.Qt.LeftButton)
        self.scene_click(0., 6.5, 5.)
        self.assertEqual(set(panel.session.pending), {'on-face', 'planar'})
        self.assertTrue(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assertFalse(lost_projections(self.manager.history_edit_graph, self.receiver.id))
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.assertFalse(self.manager.undo_solid())
