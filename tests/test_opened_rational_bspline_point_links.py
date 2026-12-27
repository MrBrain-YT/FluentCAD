"""An opening is a distinct weighted B-spline support, not a whole-face fallback."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.feature_graph import Feature
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_opened_rational_bspline_point_projection, make_round_vertex_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_rational_bspline_point_projection import (
    OPENED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST, OPENED_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST,
    OPENED_RATIONAL_BSPLINE_POINT_ARCHIVE,
)
from UI.model.sketch_round_vertex_projection import OPENED_RATIONAL_BSPLINE_VERTEX_CLOSEST, ROUND_VERTEX_FAMILY
from UI.model.snapshot import load_snapshot, save_snapshot
import test_cylindrical_point_projection_panel as controls
from test_opened_rational_bspline_point_projection import design as opened_design
from test_rational_bspline_point_links import design as earlier, top
from test_sketch_planar_datum_projection import point_params
from test_sketch_rational_bspline_point_projection import normal_query


def design():
    graph, _, _, named, datum, _, receiver, full, cut, _, _, _ = earlier()
    surface, _, opened, hole = opened_design()
    body = cad.Solid.extrude(opened, (0., 0., -3.))
    stock = Feature.create('Рациональный B-сплайн с отверстием', 'frozen_body', {'brep': encode_body(body)})
    move = Feature.create('Размещение грани с отверстием', 'move', {'translation': [0., 0., 0.]}, stock.id)
    graph = graph.inserting(len(graph.features)-1, [stock, move])
    absent, query = normal_query(surface, (4.3, .3), .29)
    graph.edit(datum.id, parameters=point_params(*query))
    return graph, named, datum, receiver, stock, move, full, cut, hole, absent


def project(graph, source, target, **settings):
    return make_opened_rational_bspline_point_projection(source.id, graph.results[source.id], target.id,
        graph.results[target.id], top(graph, target), graph.body_names[target.id], **settings)


class OpenedRationalBSplineLinksTest(TestCase):
    def test_named_and_datum_recipes_require_current_native_opened_boundary_and_archive(self):
        graph, named, datum, receiver, _, target, whole, trim, hole, absent = design()
        first, hit = project(graph, datum, target)
        second, _ = project(graph, named, target, point_name='mark')
        self.assertEqual(first['direction_mode'], OPENED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST)
        self.assertEqual(second['direction_mode'], OPENED_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST)
        self.assertGreater((hit.points[0]-absent).length, .05)
        surface, *_ = opened_design()
        self.assertAlmostEqual(hit.points[0].X, surface.Value(hole[1], .3).X(), places=8)
        for wrong in (whole, trim):
            with self.assertRaisesRegex(ValueError, 'one rectangular native-parameter opening'):
                project(graph, datum, wrong)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [first, second]})
        self.assertFalse(lost_projections(graph, receiver.id))
        with TemporaryDirectory() as directory:
            path, legacy = (Path(directory)/name for name in ('Грань с отверстием.fcad', 'Не v786.fcad'))
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), graph.to_data())
            self.assertFalse(lost_projections(reopened, receiver.id))
            with ZipFile(path) as reader, ZipFile(legacy, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], OPENED_RATIONAL_BSPLINE_POINT_ARCHIVE)
                        manifest['version'] = OPENED_RATIONAL_BSPLINE_POINT_ARCHIVE-1
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(legacy)

    def test_filled_opening_stays_lost_until_same_family_is_explicitly_relinked(self):
        graph, _, datum, receiver, replacement, target, whole, trim, _, _ = design()
        link, preview = project(graph, datum, target)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(target.id, input_id=whole.id)
        self.assertTrue(lost_projections(graph, receiver.id))
        self.assertLess((graph.results[receiver.id].linked_points[0]-preview.points[0]).length, 2.e-8)
        owner, manager = controls.CylindricalPointPanelTest.shell(self, graph, receiver)
        baseline = manager.history_edit_graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=link['id']))
        panel = owner.sketch_modifier_panel
        for wrong in (target, whole, trim):
            self.assertEqual(panel.target.findData(wrong.id), -1)
        controls.CylindricalPointPanelTest.choose(self, panel, datum.id, DATUM_PICK_ITEM, replacement.id,
                                                 top(graph, replacement))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertIn('Рациональная грань B-сплайна с отверстием', panel.face.currentText())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        repaired = manager.history_edit_graph
        (saved,) = repaired.feature_step(receiver.id).parameters['links']
        self.assertEqual((saved['id'], saved['direction_mode']), (link['id'], link['direction_mode']))
        self.assertEqual(saved['target_face']['feature_id'], replacement.id)
        self.assertFalse(lost_projections(repaired, receiver.id))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)

    def test_point_and_vertex_pickers_keep_the_opened_face_family(self):
        graph, _, datum, receiver, opened, _, whole, _, _, _ = design()
        surface, *_ = opened_design()
        _, query = normal_query(surface, (4.3, .3), .29)
        box = cad.Box(.25, .3, .4, align=(cad.Align.MIN,)*3).translate(query)
        source = Feature.create('Вершина для проекции', 'frozen_body', {'brep': encode_body(box)})
        graph = graph.inserting(len(graph.features)-1, [source])
        vertex, = (i for i, item in enumerate(graph.results[source.id].vertices())
                   if (item.center()-query).length < 1.e-8)
        index = top(graph, opened)
        family = 'rational-bspline-one-opening'
        expected, witness = make_round_vertex_projection(
            source.id, graph.results[source.id], graph.body_names[source.id], vertex,
            opened.id, graph.results[opened.id], index, graph.body_names[opened.id], family=family)
        owner, manager = controls.CylindricalPointPanelTest.shell(self, graph, receiver)
        baseline = manager.history_edit_graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection())
        panel = owner.sketch_modifier_panel
        controls.CylindricalPointPanelTest.choose(self, panel, datum.id, DATUM_PICK_ITEM, opened.id, index)
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertIn('на рациональной грани B-сплайна с отверстием', panel.message.text())
        owner.stop_sketch_modifier()

        self.assertTrue(owner.start_sketch_vertex_projection())
        panel = owner.sketch_modifier_panel
        self.assertGreaterEqual(panel.target.findData(whole.id), 0)
        controls.CylindricalPointPanelTest.choose(self, panel, source.id, vertex, opened.id, index)
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        session = manager.sketch_modifier
        self.assertLess((cad.Vector(session.review[3])-witness.points[0]).length, 2.e-8)
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        saved, = manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['direction_mode'], OPENED_RATIONAL_BSPLINE_VERTEX_CLOSEST)
        self.assertEqual(saved[ROUND_VERTEX_FAMILY], family)
        self.assertEqual(saved['source_vertex'], expected['source_vertex'])
        self.assertEqual(saved['target_face']['feature_id'], opened.id)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
