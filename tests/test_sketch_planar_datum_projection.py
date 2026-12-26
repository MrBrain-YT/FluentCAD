"""A native construction point is a typed, associative source for a planar face."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture
from test_sketch_planar_point_projection import design, project
from UI.main.shell_language import ShellLanguage
from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, make_planar_datum_projection
from UI.model.sketch_links import validate_sketch_links
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.sketch_planar_point_projection import PLANAR_DATUM_POINT_CLOSEST, PLANAR_DATUM_POINT_CLOSEST_ARCHIVE
from UI.model.snapshot import load_snapshot, save_snapshot


def point_params(x, y, z=3.8):
    return {'method': 'point', 'references': [{'kind': 'coordinates', 'point': [x, y, z]}]}


def datum_design():
    graph, surface, source, receiver = design()
    old = Feature.create('Опорная точка', 'datum_point', point_params(4.3, 5.))
    substitute = Feature.create('Другая опорная точка', 'datum_point', point_params(9., 7.))
    after = Feature.create('Будущая опорная точка', 'datum_point', point_params(2., 2.))
    graph = graph.inserting(len(graph.features) - 1, [old, substitute])
    graph = graph.inserting(len(graph.features), [after])
    return graph, surface, source, receiver, old, substitute, after


def projection(graph, datum, surface, *, link_id=None):
    return make_planar_datum_projection(datum.id, graph.results[datum.id], surface.id,
                                        graph.results[surface.id], 0, graph.body_names.get(surface.id), link_id=link_id)


class PlanarDatumProjectionTest(TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((actual-cad.Vector(expected)).length, 2.e-8)

    def test_native_datum_moves_and_retains_last_point_at_tie_without_moving_named_projection(self):
        graph, surface, source, receiver, datum, substitute, _ = datum_design()
        link, geometry = projection(graph, datum, surface)
        self.assertEqual((link['kind'], link['direction_mode']), ('datum_point', PLANAR_DATUM_POINT_CLOSEST))
        self.assertNotIn('point_name', link)
        self.assertTrue(geometry.spatial)
        self.assertFalse(geometry.edges)
        self.assert_point(geometry.points[0], (4., 5., 0.))
        named, _ = project(graph, surface, source, 'alternate')
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link, named]})
        self.assertTrue({datum.id, surface.id, source.id} <= set(feature_dependencies(graph.feature_step(receiver.id))))
        graph.edit(datum.id, parameters=point_params(9., 4.))
        self.assert_point(graph.results[receiver.id].linked_points[0], (9., 4., 0.))
        graph.edit(datum.id, parameters=point_params(6., 5.))
        self.assert_point(graph.results[receiver.id].linked_points[0], (9., 4., 0.))
        self.assert_point(graph.results[receiver.id].linked_points[1], (10., 3., 0.))
        row, = lost_projections(graph, receiver.id)
        self.assertTrue(row.can_relink and row.can_break and not row.can_group_relink)
        self.assertEqual(row.identifier, link['id'])
        repair, geometry = projection(graph, substitute, surface, link_id=link['id'])
        repaired = relink_lost_projection(graph, receiver.id, link['id'], repair, geometry)
        self.assert_point(repaired.results[receiver.id].linked_points[0], (9., 7., 0.))
        self.assertTrue(lost_projections(graph, receiver.id))
        graph.edit(datum.id, parameters=point_params(4.3, 5.))
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_point(graph.results[receiver.id].linked_points[0], (4., 5., 0.))

    def test_typed_archive_and_reject_wrong_kind_fake_point_name_or_later_source(self):
        graph, surface, source, receiver, datum, _, after = datum_design()
        link, _ = projection(graph, datum, surface)
        for changes in ({'point_name': '@fake'}, {'kind': 'sketch_point'}, {'operation': 'include'}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                validate_sketch_links([{**link, **changes}])
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'construction point'):
            projection(graph, source, surface)
        later_link, _ = projection(graph, after, surface)
        with self.assertRaisesRegex((ValueError, RuntimeError), 'later feature'):
            graph.edit(receiver.id, parameters={'entities': [], 'links': [later_link]})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot, old = (Path(work, name) for name in ('Construction projection.fcad', 'old.fcad'))
            save_snapshot(snapshot, None, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            with ZipFile(snapshot) as reader, ZipFile(old, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], PLANAR_DATUM_POINT_CLOSEST_ARCHIVE)
                        manifest['version'] -= 1
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaises(ValueError):
                load_snapshot(old)

    def test_russian_panel_selects_typed_datum_and_real_undo(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, surface, _, receiver, datum, _, after = datum_design()
        baseline = graph.to_data()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, owner.window)
        self.addCleanup(manager.stop_sketch_modifier)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        owner.report_status = self.fail
        def choose(_parent, _title, _label, entries, *_):
            self.assertEqual(entries[1], 'Точка эскиза или конструкционная точка')
            return entries[1], True
        owner.panel_inputs = SimpleNamespace(getItem=choose)
        self.assertTrue(owner.start_sketch_surface_projection())
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.assertEqual(panel.source.findData(after.id), -1)
        panel.source.setCurrentIndex(panel.source.findData(datum.id))
        self.assertIn('Конструкционная точка:', panel.source.currentText())
        self.assertEqual(panel.point.currentData(), DATUM_PICK_ITEM)
        panel.target.setCurrentIndex(panel.target.findData(surface.id))
        panel.face.setCurrentIndex(panel.face.findData(0))
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertIn('X 4.000, Y 5.000, Z 0.000', panel.message.text())
        self.assertEqual(session.review[1]['direction_mode'], PLANAR_DATUM_POINT_CLOSEST)
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assert_point(manager.history_edit_graph.results[receiver.id].linked_points[0], (4., 5., 0.))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
