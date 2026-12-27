"""Typed whole weighted B-spline links, persistence, and Russian point tools."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_rational_bspline_point_projection,
    validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_rational_bspline_point_projection import (
    RATIONAL_BSPLINE_DATUM_POINT_CLOSEST, RATIONAL_BSPLINE_NAMED_POINT_CLOSEST, RATIONAL_BSPLINE_POINT_ARCHIVE,
)
from UI.model.sketch_rational_bspline_ray import RATIONAL_BSPLINE_RAY_DATUM
from UI.model.snapshot import load_snapshot, save_snapshot
import test_cylindrical_point_projection_panel as controls
from test_rational_bezier_point_links import design as earlier_design
from test_sketch_planar_datum_projection import point_params
from test_sketch_rational_bspline_point_projection import chart, face, normal_query


def stock(name, surface, bounds=None):
    shape = cad.Solid.extrude(face(surface, bounds), (0., 0., -3.))
    return Feature.create(name, 'frozen_body', {'brep': encode_body(shape)})


def top(graph, step):
    faces = graph.results[step.id].faces()
    return max((i for i, surface in enumerate(faces) if surface.geom_type == cad.GeomType.BSPLINE),
               key=lambda i: faces[i].center().Z)


def design():
    graph, _, named, datum, spare, receiver, bezier, _, _, _ = earlier_design()
    surface = chart()
    full = stock('Рациональный B-сплайн', surface)
    cut = stock('Рациональный B-сплайн с обрезкой', surface, (2.15, 5.65, -1.5, 2.65))
    unweighted = stock('Нерациональный B-сплайн', chart(weighted=False))
    folded_chart = chart(folded=True)
    folded = stock('Складка с двумя ветвями', folded_chart)
    graph = graph.inserting(len(graph.features)-1, [full, cut, unweighted, folded])
    for point, uv in ((datum, (2.7, -.3)), (spare, (4.4, 1.4))):
        graph.edit(point.id, parameters=point_params(*normal_query(surface, uv, .42)[1]))
    return graph, surface, folded_chart, named, datum, spare, receiver, full, cut, unweighted, folded, bezier


def project(graph, source, target, **settings):
    return make_rational_bspline_point_projection(
        source.id, graph.results[source.id], target.id, graph.results[target.id],
        top(graph, target), graph.body_names[target.id], **settings)


class RationalBSplinePointLinksTest(TestCase):
    def assert_world(self, actual, expected):
        self.assertLess((cad.Vector(actual)-cad.Vector(expected)).length, 2.e-8)

    def test_typed_modes_replay_on_the_same_complete_face_after_crossing_the_knot(self):
        graph, surface, _, named, datum, _, receiver, full, cut, unweighted, _, _ = design()
        first, initial = project(graph, datum, full)
        second, _ = project(graph, named, full, point_name='mark')
        self.assertEqual(first['direction_mode'], RATIONAL_BSPLINE_DATUM_POINT_CLOSEST)
        self.assertEqual(second['direction_mode'], RATIONAL_BSPLINE_NAMED_POINT_CLOSEST)
        self.assertEqual(first['target_face']['version'], 3)
        self.assert_world(initial.points[0], surface.Value(2.7, -.3).Coord())
        with self.assertRaisesRegex(ValueError, 'point source and a stable complete'):
            validate_surface_projection({**first, 'direction_mode': RATIONAL_BSPLINE_NAMED_POINT_CLOSEST})
        for wrong in (cut, unweighted):
            with self.assertRaisesRegex((ValueError, SurfaceProjectionReferenceLost), 'complete clamped'):
                project(graph, datum, wrong)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [first, second]})
        movement = (4.4, 1.4)
        desired, query = normal_query(surface, movement, .42)
        graph.edit(datum.id, parameters=point_params(*query))
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_world(graph.results[receiver.id].linked_points[0], desired)
        self.assertEqual(graph.feature_step(receiver.id).parameters['links'][0]['target_face'], first['target_face'])
        self.assertTrue({datum.id, named.id, full.id} <= set(feature_dependencies(graph.feature_step(receiver.id))))

    def test_native_archive_reopens_and_older_schema_refuses_the_new_recipe(self):
        graph, _, _, _, datum, _, receiver, full, _, _, _, _ = design()
        link, _ = project(graph, datum, full)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as directory:
            saved, downgraded = (Path(directory)/name for name in ('Точка на сплайне.fcad', 'Не v783.fcad'))
            save_snapshot(saved, graph.latest_solid, [], [], feature_graph=graph)
            recovered = load_snapshot(saved, include_feature_graph=True)[-1]
            self.assertEqual(recovered.to_data(), graph.to_data())
            self.assertFalse(lost_projections(recovered, receiver.id))
            with ZipFile(saved) as source, ZipFile(downgraded, 'w') as dest:
                for name in source.namelist():
                    data = source.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], RATIONAL_BSPLINE_POINT_ARCHIVE)
                        manifest['version'] = 783
                        data = json.dumps(manifest)
                    dest.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(downgraded)

    def test_russian_repair_of_lost_branch_can_select_only_the_same_target_family(self):
        graph, surface, folded_chart, _, datum, spare, receiver, full, cut, plain, folded, bezier = design()
        y = folded_chart.Value(2.65, .5).Y()
        graph.edit(datum.id, parameters=point_params(.35, y, 4.))
        original, valid = project(graph, datum, folded)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [original]})
        graph.edit(datum.id, parameters=point_params(0., y, 4.))
        self.assertTrue(lost_projections(graph, receiver.id))
        self.assert_world(graph.results[receiver.id].linked_points[0], valid.points[0])
        baseline = graph.to_data()
        owner, manager = controls.CylindricalPointPanelTest.shell(self, graph, receiver)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=original['id']))
        panel = owner.sketch_modifier_panel
        for wrong in (cut, plain, bezier):
            self.assertEqual(panel.target.findData(wrong.id), -1)
        controls.CylindricalPointPanelTest.choose(self, panel, datum.id, DATUM_PICK_ITEM, folded.id, top(graph, folded))
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('единственную ближайшую точку', panel.message.text())
        controls.CylindricalPointPanelTest.choose(self, panel, spare.id, DATUM_PICK_ITEM, full.id, top(graph, full))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertIn('Целая рациональная грань B-сплайна', panel.face.currentText())
        self.assertIn('Новая точка:', panel.message.text())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        repaired = manager.history_edit_graph
        (replacement,) = repaired.feature_step(receiver.id).parameters['links']
        self.assertEqual(replacement['id'], original['id'])
        self.assertEqual(replacement['direction_mode'], original['direction_mode'])
        self.assertEqual(replacement['target_face']['feature_id'], full.id)
        self.assert_world(repaired.results[receiver.id].linked_points[0], surface.Value(4.4, 1.4).Coord())
        self.assertFalse(lost_projections(repaired, receiver.id))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)

    def test_new_russian_datum_command_previews_the_native_foot(self):
        graph, surface, _, _, datum, _, receiver, full, *_ = design()
        owner, manager = controls.CylindricalPointPanelTest.shell(self, graph, receiver)
        self.assertTrue(owner.start_sketch_surface_projection())
        panel = owner.sketch_modifier_panel
        controls.CylindricalPointPanelTest.choose(self, panel, datum.id, DATUM_PICK_ITEM, full.id, top(graph, full))
        self.assertIn('Ближайшая точка на рациональной грани B-сплайна', panel.message.text())
        expected, origin = normal_query(surface, (2.7, -.3), .42)
        self.assert_world(panel.session.review[3], expected)
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('vector'))
        for axis, component in zip('XYZ', expected-origin, strict=True):
            panel.direction.components[axis].setText(format(component, '.16g'))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertEqual(panel.session.review[1]['direction_mode'], RATIONAL_BSPLINE_RAY_DATUM)
        self.assert_world(panel.session.review[3], expected)
        QtTest.QTest.mouseClick(panel.direction.flip, QtCore.Qt.LeftButton)
        self.assertIn('Луч не пересекает', panel.message.text())
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertFalse(panel.session.markers)
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())

    def test_vertex_tool_preserves_bezier_and_filters_unweighted_knots(self):
        graph, _, _, _, _, _, receiver, full, _, plain, _, bezier = design()
        owner, _ = controls.CylindricalPointPanelTest.shell(self, graph, receiver)
        self.assertTrue(owner.start_sketch_vertex_projection())
        panel = owner.sketch_modifier_panel
        self.assertGreaterEqual(panel.target.findData(bezier.id), 0)
        index = panel.target.findData(full.id)
        self.assertGreaterEqual(index, 0)
        panel.target.setCurrentIndex(index)
        self.assertGreaterEqual(panel.face.findData(top(graph, full)), 0)
        index = panel.target.findData(plain.id)
        if index >= 0:
            panel.target.setCurrentIndex(index)
            self.assertEqual(panel.face.findData(top(graph, plain)), -1)
