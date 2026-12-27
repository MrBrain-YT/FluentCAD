"""Two openings stay distinct from a one-opening projection through save and repair."""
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
from UI.model.project_to_surface import make_double_opened_rational_bspline_point_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_rational_bspline_point_projection import (
    DOUBLE_OPENED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST, DOUBLE_OPENED_RATIONAL_BSPLINE_POINT_ARCHIVE,
)
from UI.model.snapshot import load_snapshot, save_snapshot
import test_cylindrical_point_projection_panel as controls
from test_double_opened_rational_bspline_point_projection import design as double_opened
from test_opened_rational_bspline_point_links import design as earlier
from test_rational_bspline_point_links import top
from test_sketch_planar_datum_projection import point_params
from test_sketch_rational_bspline_point_projection import normal_query


def design():
    graph, _, datum, receiver, single, _, full, _, _, _ = earlier()
    surface, face, holes = double_opened()
    stock = Feature.create('Рациональный B-сплайн с двумя отверстиями', 'frozen_body',
                           {'brep': encode_body(cad.Solid.extrude(face, (0., 0., -3.)))})
    moving = Feature.create('Подвижная грань с двумя отверстиями', 'move',
                            {'translation': [0., 0., 0.]}, stock.id)
    graph = graph.inserting(len(graph.features)-1, [stock, moving])
    _, query = normal_query(surface, (3.07, .14), .27)
    graph.edit(datum.id, parameters=point_params(*query))
    return graph, surface, holes, datum, receiver, single, full, stock, moving


def project(graph, source, target):
    return make_double_opened_rational_bspline_point_projection(
        source.id, graph.results[source.id], target.id, graph.results[target.id],
        top(graph, target), graph.body_names[target.id])


class DoubleOpenedRationalBSplineLinksTest(TestCase):
    def test_link_reaches_second_wall_after_source_move_and_requires_v788(self):
        graph, surface, holes, datum, receiver, single, _, stock, _ = design()
        initial, first = project(graph, datum, stock)
        self.assertEqual(initial['direction_mode'], DOUBLE_OPENED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST)
        self.assertAlmostEqual(first.points[0].X, surface.Value(holes[0][1], .14).X(), places=8)
        with self.assertRaisesRegex(ValueError, 'two disjoint'):
            project(graph, datum, single)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [initial]})
        _, query = normal_query(surface, (3.72, 1.32), .27)
        graph.edit(datum.id, parameters=point_params(*query))
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assertAlmostEqual(graph.results[receiver.id].linked_points[0].X,
                               surface.Value(holes[1][0], 1.32).X(), places=8)
        (saved,) = graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['target_face'], initial['target_face'])
        self.assertEqual(saved['id'], initial['id'])
        with TemporaryDirectory() as directory:
            current, legacy = (Path(directory)/name for name in ('Два отверстия.fcad', 'Не v787.fcad'))
            save_snapshot(current, graph.latest_solid, [], [], feature_graph=graph)
            restored = load_snapshot(current, include_feature_graph=True)[-1]
            self.assertEqual(restored.to_data(), graph.to_data())
            with ZipFile(current) as reader, ZipFile(legacy, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], DOUBLE_OPENED_RATIONAL_BSPLINE_POINT_ARCHIVE)
                        manifest['version'] = DOUBLE_OPENED_RATIONAL_BSPLINE_POINT_ARCHIVE-1
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(legacy)

    def test_russian_repair_cannot_substitute_a_face_with_only_one_opening(self):
        graph, _, _, datum, receiver, single, full, stock, moving = design()
        original, expected = project(graph, datum, moving)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [original]})
        graph.edit(moving.id, input_id=single.id)
        self.assertTrue(lost_projections(graph, receiver.id))
        self.assertLess((graph.results[receiver.id].linked_points[0]-expected.points[0]).length, 2.e-8)
        owner, manager = controls.CylindricalPointPanelTest.shell(self, graph, receiver)
        baseline = manager.history_edit_graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=original['id']))
        panel = owner.sketch_modifier_panel
        for wrong in (single, full, moving):
            self.assertEqual(panel.target.findData(wrong.id), -1)
        controls.CylindricalPointPanelTest.choose(self, panel, datum.id, DATUM_PICK_ITEM, stock.id, top(graph, stock))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertIn('с двумя отверстиями', panel.face.currentText())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        after = manager.history_edit_graph
        (saved,) = after.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['id'], original['id'])
        self.assertEqual(saved['direction_mode'], original['direction_mode'])
        self.assertFalse(lost_projections(after, receiver.id))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
