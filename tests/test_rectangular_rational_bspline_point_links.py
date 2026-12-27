"""Separate trimmed weighted B-spline recipe with typed history and scoped repair."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.feature_graph import Feature
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_rectangular_rational_bspline_point_projection,
    rebuild_surface_projection, validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_rational_bspline_point_projection import (
    RECTANGULAR_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST, RECTANGULAR_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST,
    RECTANGULAR_RATIONAL_BSPLINE_POINT_ARCHIVE,
)
from UI.model.snapshot import load_snapshot, save_snapshot
import test_cylindrical_point_projection_panel as controls
from test_rational_bspline_point_links import design, project, top
from test_sketch_planar_datum_projection import point_params
from test_sketch_rational_bspline_point_projection import normal_query


def trimmed_project(graph, source, target, **settings):
    return make_rectangular_rational_bspline_point_projection(
        source.id, graph.results[source.id], target.id, graph.results[target.id],
        top(graph, target), graph.body_names[target.id], **settings)


class RectangularRationalBSplineLinksTest(TestCase):
    def assert_world(self, actual, expected):
        self.assertLess((cad.Vector(actual)-cad.Vector(expected)).length, 2.e-8)

    def test_exact_mode_follows_a_source_across_internal_knot_on_a_trimmed_face(self):
        graph, surface, _, named, datum, _, receiver, full, cut, _, _, _ = design()
        trimmed, initial = trimmed_project(graph, datum, cut)
        whole, _ = project(graph, datum, full)
        named_link, _ = trimmed_project(graph, named, cut, point_name='mark')
        self.assertEqual(trimmed['direction_mode'], RECTANGULAR_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST)
        self.assertEqual(named_link['direction_mode'], RECTANGULAR_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST)
        self.assertEqual(trimmed['target_face']['version'], 3)
        self.assert_world(initial.points[0], surface.Value(2.7, -.3).Coord())
        with self.assertRaisesRegex(ValueError, 'stable trimmed weighted B-spline'):
            validate_surface_projection({**trimmed, 'direction_mode': RECTANGULAR_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST})
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'proper weighted B-spline subtrim'):
            rebuild_surface_projection({**trimmed, 'target_face': whole['target_face']},
                                       graph.results[datum.id], graph.results[full.id], graph.body_names[full.id])
        graph.edit(receiver.id, parameters={'entities': [], 'links': [trimmed, named_link, whole]})
        expected, query = normal_query(surface, (4.5, 1.2), .37)
        graph.edit(datum.id, parameters=point_params(*query))
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_world(graph.results[receiver.id].linked_points[0], expected)
        self.assertEqual(graph.feature_step(receiver.id).parameters['links'][0]['target_face'], trimmed['target_face'])

    def test_archive_pins_both_modes_and_does_not_load_as_v784(self):
        graph, _, _, _, datum, _, receiver, full, cut, _, _, _ = design()
        links = [project(graph, datum, full)[0], trimmed_project(graph, datum, cut)[0]]
        graph.edit(receiver.id, parameters={'entities': [], 'links': links})
        with TemporaryDirectory() as directory:
            current, old = (Path(directory)/name for name in ('Две области B-сплайна.fcad', 'Не v784.fcad'))
            save_snapshot(current, graph.latest_solid, [], [], feature_graph=graph)
            restored = load_snapshot(current, include_feature_graph=True)[-1]
            self.assertEqual(restored.to_data(), graph.to_data())
            self.assertFalse(lost_projections(restored, receiver.id))
            with ZipFile(current) as reader, ZipFile(old, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], RECTANGULAR_RATIONAL_BSPLINE_POINT_ARCHIVE)
                        manifest['version'] = 784
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old)

    def test_russian_repair_never_substitutes_the_complete_spline_face(self):
        graph, surface, _, _, datum, _, receiver, full, cut, plain, _, bezier = design()
        move = Feature.create('Размещённая обрезанная грань B-сплайна', 'move',
                              {'translation': [0., 0., 0.]}, cut.id)
        graph = graph.inserting(len(graph.features)-1, [move])
        link, preview = trimmed_project(graph, datum, move)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(move.id, input_id=full.id)
        self.assertTrue(lost_projections(graph, receiver.id))
        self.assert_world(graph.results[receiver.id].linked_points[0], preview.points[0])
        baseline = graph.to_data()
        owner, manager = controls.CylindricalPointPanelTest.shell(self, graph, receiver)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=link['id']))
        panel = owner.sketch_modifier_panel
        for wrong in (full, plain, bezier, move):
            self.assertEqual(panel.target.findData(wrong.id), -1)
        controls.CylindricalPointPanelTest.choose(self, panel, datum.id, DATUM_PICK_ITEM, cut.id, top(graph, cut))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertIn('Обрезанная рациональная грань B-сплайна', panel.face.currentText())
        self.assertIn('Новая точка:', panel.message.text())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        repaired = manager.history_edit_graph
        (replacement,) = repaired.feature_step(receiver.id).parameters['links']
        self.assertEqual((replacement['id'], replacement['direction_mode']), (link['id'], link['direction_mode']))
        self.assertEqual(replacement['target_face']['feature_id'], cut.id)
        self.assertFalse(lost_projections(repaired, receiver.id))
        self.assert_world(repaired.results[receiver.id].linked_points[0], surface.Value(2.7, -.3).Coord())
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
